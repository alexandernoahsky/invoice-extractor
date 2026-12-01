from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.ai import AIExtractor
from app.models import Invoice

from .pdf_helper import make_pdf

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("EXTRACTOR_ENGINE", "rules")
    return TestClient(main.app)


@pytest.fixture
def ai_client(monkeypatch):
    """Client wired to a mocked AI provider (no network, no cost)."""
    fake = MagicMock()
    monkeypatch.setenv("EXTRACTOR_ENGINE", "ai")
    monkeypatch.setattr(main, "ai_extractor", lambda: AIExtractor(client=fake, model="test-model"))
    return TestClient(main.app), fake


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["engine"] == "rules"


def test_rules_extracts_clean_invoice(client):
    text = (SAMPLES / "kamloops-hvac.txt").read_text()
    body = client.post("/extract", json={"text": text}).json()
    inv = body["invoice"]
    assert body["engine"] == "rules"
    assert inv["vendor_name"] == "North Shore Heating & Cooling Ltd."
    assert inv["invoice_number"] == "NS-20481"
    assert inv["invoice_date"] == "2026-11-14"
    assert inv["due_date"] == "2026-12-14"
    assert inv["currency"] == "CAD"
    assert inv["subtotal"] == 378.00
    assert inv["tax"] == 45.36
    assert inv["total"] == 423.36
    assert len(inv["line_items"]) == 3
    assert inv["line_items"][1] == {"description": "Replacement filter (MERV 13)", "quantity": 2.0,
                                    "unit_price": 34.5, "amount": 69.0}
    assert body["warnings"] == []


def test_rules_flags_mismatched_totals(client):
    text = "Acme\nSubtotal: $100.00\nGST: $5.00\nTotal: $200.00 CAD"
    body = client.post("/extract", json={"text": text}).json()
    assert any("does not equal" in w for w in body["warnings"])


def test_rules_handles_text_without_fields(client):
    body = client.post("/extract", json={"text": "hello"}).json()
    assert body["invoice"]["total"] is None
    assert "No total found." in body["warnings"]


def test_text_file_upload(client):
    data = (SAMPLES / "kamloops-hvac.txt").read_bytes()
    res = client.post("/extract/file", files={"file": ("inv.txt", data, "text/plain")})
    assert res.status_code == 200
    assert res.json()["invoice"]["total"] == 423.36


def test_rejects_binary_non_pdf(client):
    res = client.post("/extract/file", files={"file": ("x.bin", b"\xff\xfe\x00\x01", "application/octet-stream")})
    assert res.status_code == 415


def test_rejects_corrupt_pdf(client):
    res = client.post("/extract/file", files={"file": ("x.pdf", b"%PDF-garbage", "application/pdf")})
    assert res.status_code == 400


def test_rejects_oversized_upload(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 10)
    res = client.post("/extract/file", files={"file": ("big.txt", b"x" * 11, "text/plain")})
    assert res.status_code == 413


def test_empty_text_rejected(client):
    assert client.post("/extract", json={"text": ""}).status_code == 422


def test_ai_engine_uses_structured_output(ai_client):
    client, fake = ai_client
    fake.beta.messages.parse.return_value = MagicMock(
        stop_reason="end_turn",
        parsed_output=Invoice(vendor_name="Chen Web Studio", total=414.0, currency="USD"),
    )
    body = client.post("/extract", json={"text": "messy email"}).json()
    assert body["engine"] == "ai"
    assert body["invoice"]["total"] == 414.0
    kwargs = fake.beta.messages.parse.call_args.kwargs
    assert kwargs["output_format"] is Invoice
    assert kwargs["model"] == "test-model"


def test_ai_engine_sends_pdf_as_document(ai_client):
    client, fake = ai_client
    fake.beta.messages.parse.return_value = MagicMock(stop_reason="end_turn", parsed_output=Invoice(total=1.0))
    res = client.post("/extract/file", files={"file": ("inv.pdf", b"%PDF-1.4 fake", "application/pdf")})
    assert res.status_code == 200
    content = fake.beta.messages.parse.call_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "document"


def test_ai_refusal_returns_422(ai_client):
    client, fake = ai_client
    fake.beta.messages.parse.return_value = MagicMock(stop_reason="refusal", parsed_output=None)
    assert client.post("/extract", json={"text": "x"}).status_code == 422


def test_ai_requires_model(monkeypatch):
    monkeypatch.delenv("AI_MODEL", raising=False)
    with pytest.raises(RuntimeError):
        AIExtractor(client=MagicMock())


def test_rules_reads_text_pdf(client):
    pdf = make_pdf(["Acme Plumbing", "Invoice #: P-77", "Total: 99.50 CAD"])
    res = client.post("/extract/file", files={"file": ("inv.pdf", pdf, "application/pdf")})
    assert res.status_code == 200
    assert res.json()["invoice"]["invoice_number"] == "P-77"
    assert res.json()["invoice"]["total"] == 99.50


def test_fake_pdf_extension_rejected(client):
    res = client.post("/extract/file", files={"file": ("inv.pdf", b"not a pdf", "application/pdf")})
    assert res.status_code == 415


def test_text_size_limit(client, monkeypatch):
    from app import models
    res = client.post("/extract", json={"text": "x" * (models.MAX_TEXT_CHARS + 1)})
    assert res.status_code in (413, 422)


def test_streaming_body_limit(client):
    res = client.post("/extract", content=b"{" + b" " * (main.MAX_UPLOAD_BYTES + 100_000) + b"}",
                      headers={"content-type": "application/json"})
    assert res.status_code == 413


def test_api_key_required_when_set(client, monkeypatch):
    monkeypatch.setenv("API_KEY", "s3cret")
    assert client.post("/extract", json={"text": "Acme"}).status_code == 401
    assert client.post("/extract", json={"text": "Acme"}, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post("/extract", json={"text": "Acme"}, headers={"X-API-Key": "s3cret"}).status_code == 200


def _api_error(cls, status):
    import httpx
    req = httpx.Request("POST", "https://example.invalid")
    return cls("boom", response=httpx.Response(status, request=req), body=None)


@pytest.mark.parametrize("error, status", [
    (lambda: _api_error(__import__("anthropic").BadRequestError, 400), 422),
    (lambda: _api_error(__import__("anthropic").RateLimitError, 429), 503),
    (lambda: _api_error(__import__("anthropic").InternalServerError, 500), 502),
])
def test_ai_error_mapping(ai_client, error, status):
    client, fake = ai_client
    fake.beta.messages.parse.side_effect = error()
    assert client.post("/extract", json={"text": "x"}).status_code == status


def test_ai_max_tokens_returns_json_502(ai_client):
    client, fake = ai_client
    fake.beta.messages.parse.return_value = MagicMock(stop_reason="max_tokens", parsed_output=None)
    res = client.post("/extract", json={"text": "x"})
    assert res.status_code == 502
    assert "detail" in res.json()

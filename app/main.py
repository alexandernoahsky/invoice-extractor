"""Invoice Extractor API."""

from __future__ import annotations

import io
import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path

import anthropic
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from pypdf import PdfReader

from . import rules
from .ai import AIExtractor, ExtractionFailed, ExtractionRefused, is_configured
from .limits import BodySizeLimitMiddleware
from .models import ExtractRequest, ExtractResponse, Invoice

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
log = logging.getLogger("invoice-extractor")

MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
INDEX_HTML = (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")

app = FastAPI(
    title="Invoice Extractor",
    description="Turn invoices and receipts (text or PDF) into clean, structured JSON.",
    version="1.1.0",
)
# Reject oversized bodies while they stream in, before anything is buffered to disk.
app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_UPLOAD_BYTES + 64 * 1024)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """If API_KEY is set, every extraction request must send it in the X-API-Key header."""
    expected = os.getenv("API_KEY")
    if expected and not (x_api_key and secrets.compare_digest(x_api_key, expected)):
        raise HTTPException(status_code=401, detail="Missing or invalid API key.")


def engine() -> str:
    forced = os.getenv("EXTRACTOR_ENGINE", "").lower()
    if forced in ("ai", "rules"):
        return forced
    return "ai" if is_configured() else "rules"


@lru_cache(maxsize=1)
def ai_extractor() -> AIExtractor:
    return AIExtractor()


def _run_ai(method: str, payload: str | bytes) -> Invoice:
    try:
        return getattr(ai_extractor(), method)(payload)
    except ExtractionRefused as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except ExtractionFailed as e:
        log.error("AI extraction failed: %s", e)
        raise HTTPException(status_code=502, detail="The AI engine could not extract this document.") from e
    except anthropic.AuthenticationError as e:
        raise HTTPException(status_code=500, detail="AI provider credentials are invalid.") from e
    except anthropic.RateLimitError as e:
        raise HTTPException(status_code=503, detail="Rate limited by the AI provider; retry shortly.") from e
    except anthropic.BadRequestError as e:
        log.warning("AI provider rejected the document: %s", e.message)
        raise HTTPException(status_code=422, detail="The document could not be processed (too large or unreadable).") from e
    except anthropic.APIStatusError as e:
        log.error("AI provider error %s: %s", e.status_code, e.message)
        raise HTTPException(status_code=502, detail="AI provider error; retry later.") from e
    except anthropic.APIConnectionError as e:
        raise HTTPException(status_code=502, detail="Could not reach the AI provider.") from e


def _extract_text(text: str) -> ExtractResponse:
    if engine() == "ai":
        return ExtractResponse(engine="ai", invoice=_run_ai("from_text", text))
    invoice, warnings = rules.extract(text)
    return ExtractResponse(engine="rules", invoice=invoice, warnings=warnings)


def _extract_pdf(data: bytes) -> ExtractResponse:
    if engine() == "ai":
        return ExtractResponse(engine="ai", invoice=_run_ai("from_pdf", data))
    try:
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    except Exception as e:
        raise HTTPException(status_code=400, detail="Could not read that PDF.") from e
    if not text.strip():
        raise HTTPException(status_code=422, detail="PDF has no text layer (scanned?). Enable the AI engine to read it.")
    return _extract_text(text)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "engine": engine(), "ai_configured": is_configured(), "auth_required": bool(os.getenv("API_KEY"))}


@app.post("/extract", response_model=ExtractResponse, dependencies=[Depends(require_api_key)])
def extract_text(req: ExtractRequest) -> ExtractResponse:
    # Sync route: FastAPI runs it in a worker thread, so slow AI calls never block the event loop.
    return _extract_text(req.text)


@app.post("/extract/file", response_model=ExtractResponse, dependencies=[Depends(require_api_key)])
async def extract_file(file: UploadFile = File(...)) -> ExtractResponse:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large.")

    if data.startswith(b"%PDF-"):
        return await run_in_threadpool(_extract_pdf, data)
    if (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="That file is not a valid PDF.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise HTTPException(status_code=415, detail="Upload a PDF or a UTF-8 text file.") from e
    if not text.strip():
        raise HTTPException(status_code=422, detail="File is empty.")
    return await run_in_threadpool(_extract_text, text)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX_HTML

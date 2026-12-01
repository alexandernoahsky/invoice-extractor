"""LLM-powered extractor: handles messy emails, scanned PDFs and odd layouts."""

from __future__ import annotations

import base64
import os

import anthropic

from .models import Invoice

SYSTEM = (
    "You extract structured data from invoices and receipts. "
    "Return only values that appear in the document; use null when a field is missing. "
    "Dates must be ISO format (YYYY-MM-DD). Amounts are plain numbers without currency symbols. "
    "`tax` is the sum of all taxes (GST, PST, HST, QST, VAT, sales tax). "
    "Infer `currency` as an ISO 4217 code only when the document makes it clear."
)


class ExtractionRefused(RuntimeError):
    pass


class ExtractionFailed(RuntimeError):
    pass


def model_name() -> str | None:
    return os.getenv("AI_MODEL") or None


def is_configured() -> bool:
    has_key = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))
    return has_key and model_name() is not None


class AIExtractor:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str | None = None) -> None:
        # Bounded timeout/retries so a stuck request cannot tie up a worker thread.
        self.client = client or anthropic.Anthropic(timeout=90.0, max_retries=2)
        self.model = model or model_name()
        if not self.model:
            raise ExtractionFailed("AI_MODEL is not set.")

    def _run(self, content: list[dict]) -> Invoice:
        response = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM,
            output_config={"effort": "low"},
            # If the model declines, the provider retries the request on a default substitute model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": content}],
            output_format=Invoice,
        )
        if response.stop_reason == "refusal":
            raise ExtractionRefused("The model declined to process this document.")
        if response.parsed_output is None:
            raise ExtractionFailed(f"No structured output (stop_reason={response.stop_reason}).")
        return response.parsed_output

    def from_text(self, text: str) -> Invoice:
        return self._run([{"type": "text", "text": f"Extract the invoice fields:\n\n{text}"}])

    def from_pdf(self, data: bytes) -> Invoice:
        return self._run([
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.standard_b64encode(data).decode("ascii"),
                },
            },
            {"type": "text", "text": "Extract the invoice fields from this PDF."},
        ])

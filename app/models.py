"""Data shapes returned by the API."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

MAX_TEXT_CHARS = 1_000_000


class LineItem(BaseModel):
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None


class Invoice(BaseModel):
    """Structured fields pulled out of an invoice or receipt."""

    vendor_name: Optional[str] = Field(None, description="Business that issued the invoice")
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = Field(None, description="ISO date, YYYY-MM-DD")
    due_date: Optional[str] = Field(None, description="ISO date, YYYY-MM-DD")
    currency: Optional[str] = Field(None, description="ISO 4217 code, e.g. CAD or USD")
    subtotal: Optional[float] = None
    tax: Optional[float] = Field(None, description="Total of all taxes (GST, PST, HST, VAT...)")
    total: Optional[float] = None
    line_items: list[LineItem] = Field(default_factory=list)


class ExtractRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT_CHARS, description="Raw invoice text (e.g. an email body)")


class ExtractResponse(BaseModel):
    engine: Literal["ai", "rules"]
    invoice: Invoice
    warnings: list[str] = Field(default_factory=list)

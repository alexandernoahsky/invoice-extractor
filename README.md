# Invoice Extractor

[![License: MIT](https://img.shields.io/github/license/alexandernoahsky/invoice-extractor)](LICENSE) ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

A small, production-style API that turns invoices, receipts and billing emails into clean, structured JSON for spreadsheets, bookkeeping tools or accounting software.

![An invoice on the left and the extracted JSON on the right](docs/images/web-page.png)

- **Two engines:**
  - **AI:** uses a large language model with schema-validated structured output. It handles messy emails, odd layouts and scanned PDFs.
  - **Rules:** a free, offline regex engine for clean, typical invoices. It is used automatically when no API key is set.
- **Input:** raw text, `.txt` uploads or PDFs.
- **Checks:** flags invoices where the subtotal plus tax doesn't match the total.
- **Hardened:**
  - Optional API-key authentication.
  - Request size limits enforced while the upload streams in.
  - A rules engine that processes text line by line, so hostile input can't stall the server.
  - Bounded timeouts on AI calls.
- **Deployment:** Dockerized, with a health check, a non-root container user and two workers. It binds to localhost by default. Configuration comes from environment variables.
- **Tests:** a pytest suite covers both engines. The AI provider is mocked, so tests are free and offline.
- **Interfaces:** a built-in web page at `/` and interactive API docs at `/docs`.

## Quick start

```bash
cp .env.example .env          # optional: add ANTHROPIC_API_KEY and AI_MODEL to use the AI engine
docker compose up --build
```

Open http://localhost:8000 to use the web page, or http://localhost:8000/docs for the API docs.

```bash
curl -X POST localhost:8000/extract/file -F file=@samples/kamloops-hvac.txt
```

```json
{
  "engine": "rules",
  "invoice": {
    "vendor_name": "North Shore Heating & Cooling Ltd.",
    "invoice_number": "NS-20481",
    "invoice_date": "2026-11-14",
    "due_date": "2026-12-14",
    "currency": "CAD",
    "subtotal": 378.0,
    "tax": 45.36,
    "total": 423.36,
    "line_items": [
      {"description": "Furnace annual service", "quantity": 1.0, "unit_price": 189.0, "amount": 189.0},
      {"description": "Replacement filter (MERV 13)", "quantity": 2.0, "unit_price": 34.5, "amount": 69.0},
      {"description": "Thermostat install (labour)", "quantity": 1.0, "unit_price": 120.0, "amount": 120.0}
    ]
  },
  "warnings": []
}
```

With the AI engine, unstructured input such as `samples/messy-email.txt` (a casual email with the amount buried in a sentence) also comes back as the same clean JSON.

## API

![Interactive API docs](docs/images/api-docs.png)

| Method | Path | Body | Returns |
|---|---|---|---|
| `POST` | `/extract` | `{"text": "..."}` (max 1,000,000 characters) | `ExtractResponse` |
| `POST` | `/extract/file` | multipart `file` (PDF or UTF-8 text, max 10 MB) | `ExtractResponse` |
| `GET` | `/health` | none | `{"status": "ok", "engine": "ai" \| "rules", "ai_configured": bool, "auth_required": bool}` |

When `API_KEY` is set, both `/extract` endpoints require an `X-API-Key` header.

Errors use standard HTTP codes, always with a JSON `detail` message:
- 400: the PDF is corrupt
- 401: the API key is missing or wrong
- 413: the request is too large
- 415: unsupported file type
- 422: invalid or unreadable input, or the AI engine declined the document
- 500: AI provider credentials are invalid
- 502/503: the AI provider failed or is rate limited

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | AI provider key (Anthropic API) |
| `AI_MODEL` | none | Model ID to use. The AI engine turns on when this and the key are set |
| `EXTRACTOR_ENGINE` | auto | Forces `ai` or `rules` |
| `API_KEY` | none | When set, requests must send it in `X-API-Key` |
| `WEB_CONCURRENCY` | 2 (Docker) | Number of worker processes |
| `LOG_LEVEL` | `INFO` | Logging level |
| `MAX_UPLOAD_BYTES` | 10485760 | Upload size limit |

The AI engine uses server-side fallback: if the model declines a request, the API retries it on a default substitute model.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
uvicorn app.main:app --reload
```

## Project layout

```
app/
  main.py      FastAPI routes, auth, file handling, error mapping
  limits.py    Streaming request-size limit (ASGI middleware)
  ai.py        AI engine (structured output, PDF input)
  rules.py     Offline regex engine
  models.py    Pydantic schemas for requests and responses
  static/      Single-page web interface
tests/         pytest suite (both engines, limits, auth, hostile input)
samples/       Example invoices
```

## License

MIT. See [LICENSE](LICENSE).

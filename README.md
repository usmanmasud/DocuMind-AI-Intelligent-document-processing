# DocuMind AI — Intelligent document processing

DocuMind reads business documents, works out what they are, extracts the data that matters, checks it
against business rules, and routes each document to the right work queue. Reviewers then correct,
approve or reject documents in a web app, with every action recorded in an audit log.

Built for teams that process invoices, contracts, claims, statements and forms by hand: banks,
insurers, law firms and government contractors.

## What it does

| Capability | Details |
|---|---|
| **Read** | PDF, Word (.docx), text, Markdown, CSV, and images (PNG, JPG, WebP, GIF). Scanned PDFs and images are read by Claude's vision. |
| **Classify** | Invoice, receipt, purchase order, contract, bank statement, insurance claim, or other, with a confidence score. |
| **Extract** | Typed fields per document type: amounts, dates, parties, references and invoice line items. Each field gets a confidence score. |
| **Validate** | Missing required fields; subtotal + tax = total; line-item math; opening + credits − debits = closing balance; date logic (due before issue, expired or expiring contracts, future incidents, late claims); auto-renewal and missing signature or governing-law warnings; duplicate detection (same file, or same invoice/claim/PO number). |
| **Route** | Editable priority-ordered rules (e.g. *invoice and total > 10,000 → finance-approval*). Documents that fail validation or have low confidence go to review queues. |
| **Compare** | Field-by-field and redlined text comparison, e.g. contract v1 against v2. Invoice ↔ purchase-order matching on PO number, vendor and amount. |
| **Review** | Edit fields, reclassify, re-validate, approve (approving over errors needs a comment) or reject (needs a reason). |
| **Export** | Per-document JSON or CSV, and a CSV of the whole document list. |
| **Audit** | Upload, processing, every field change (before and after values), approvals, rejections and rule changes. |

## Quick start

Needs Python 3.10 or later.

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python scripts/make_samples.py    # optional: realistic sample documents in ./samples (needs fpdf2: pip install -r requirements-dev.txt)
python run.py                     # http://127.0.0.1:8000
```

Open http://127.0.0.1:8000 and drop the files from `samples/` onto the Upload page.
The API is documented interactively at http://127.0.0.1:8000/docs.

## AI engines

DocuMind has two engines behind one interface:

- **Claude** (`claude-opus-5-5`) is used automatically when Anthropic credentials are available.
  It classifies in one call and extracts in a second, both with strict JSON-schema structured outputs.
  Documents with no text layer (scans, photos) are sent to Claude as PDF or image blocks.
  Server-side refusal fallback is turned on. If a Claude call fails, the document is processed by
  the rule engine instead, and the document page says so.
- **Offline rule engine** is used when no credentials are set. It is deterministic, needs no network, and
  handles cleanly laid-out digital documents well. It cannot read scans or images.

To use Claude, either set `ANTHROPIC_API_KEY` before starting the server (picked up automatically), or sign in
with `ant auth login` and start the server with `DOCUMIND_ENGINE=claude`. The sidebar shows which engine is active.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DOCUMIND_ENGINE` | `auto` | `auto`, `claude` or `rules` |
| `DOCUMIND_MODEL` | `claude-opus-5-5` | Claude model ID |
| `DOCUMIND_EFFORT` | `medium` | Claude effort: `low`, `medium`, `high`, `xhigh`, `max` |
| `DOCUMIND_DATA_DIR` | `./data` | SQLite database and stored uploads |
| `DOCUMIND_API_KEY` | *(unset)* | If set, every `/api` route except `/api/health` requires header `X-API-Key`. The web app prompts for it. |
| `DOCUMIND_MAX_UPLOAD_MB` | `25` | Per-file upload limit |

## API overview

```
POST   /api/documents                  upload one or more files (multipart field "files"); processed in the background
GET    /api/documents                  list; filters: status, queue, doc_type, q, limit, offset
GET    /api/documents/{id}             full record: text, fields, confidence, validation, queue
PATCH  /api/documents/{id}             {"doc_type"?, "fields"?, "actor"?} — re-validates and re-routes
POST   /api/documents/{id}/approve     {"actor", "comment"}
POST   /api/documents/{id}/reject      {"actor", "comment"}  (comment required)
POST   /api/documents/{id}/reprocess
GET    /api/documents/{id}/file        original file
GET    /api/documents/{id}/export      ?format=json|csv
GET    /api/documents/{id}/audit
DELETE /api/documents/{id}
POST   /api/compare                    {"a": id, "b": id}
GET    /api/queues | /api/stats | /api/audit | /api/export.csv | /api/doc-types
GET    /api/rules   POST /api/rules   PUT/DELETE /api/rules/{id}   POST /api/rules/test (dry run)
```

Routing rule conditions use `field`, `op` and `value`. `field` can be `doc_type`, `confidence`,
`validation_status`, `duplicate`, `filename`, or any extracted field as `fields.<name>`.
`op` is one of `eq neq gt gte lt lte contains in exists missing`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium     # for the browser test
python -m pytest
```

- `test_rule_engine.py`: classification and extraction on every sample document, plus date and amount parsing.
- `test_validation_routing.py`: business rules, rule operators, routing priority, comparison and PO matching.
- `test_claude_engine.py`: Claude request shape, structured-output schemas, scanned-PDF handling, refusals, and
  fallback to the rule engine. Uses a fake client, so no network or key is needed.
- `test_api_e2e.py`: the full HTTP workflow: batch upload → classify → validate → route → edit →
  approve/reject → compare → rules → export, plus duplicates, bad files, auth and persistence.
- `test_ui_e2e.py`: starts the real server and drives Chromium through the reviewer workflow.

## Project layout

```
documind/
  main.py            FastAPI app and HTTP routes
  pipeline.py        read → classify/extract → validate → dedupe → route
  engines/           claude_engine.py, rule_engine.py
  schemas.py         document types and fields
  validation.py      business-rule checks
  routing.py         rule evaluation and default rules
  compare.py         field/text diff and invoice ↔ PO matching
  db.py              SQLite persistence and audit log
  text_extract.py    PDF/DOCX/CSV/text extraction
  static/            web app (no build step)
scripts/make_samples.py
tests/
```

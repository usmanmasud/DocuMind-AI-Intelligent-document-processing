# DocuMind AI — Intelligent document processing

DocuMind reads business documents, works out what they are, extracts the data that matters, checks it
against business rules, and routes each document to the right work queue. Reviewers then correct,
approve or reject documents in a web app, with every action recorded in an audit log.

Built for teams that process invoices, contracts, claims, statements and forms by hand: banks,
insurers, law firms and government contractors.

## What it does

| Capability | Details |
|---|---|
| **Read** | PDF, Word (.docx), text, Markdown, CSV, and scans or photos (PNG, JPG, TIFF, BMP, WebP, GIF, image-only PDFs), which are read with free local OCR (Tesseract). |
| **Classify** | Invoice, receipt, purchase order, contract, bank statement, insurance claim, or other, with a confidence score. |
| **Extract** | Typed fields per document type: amounts, dates, parties, references and invoice line items. Each field gets a confidence score. |
| **Validate** | Missing required fields; subtotal + tax = total; line-item math; opening + credits − debits = closing balance; date logic (due before issue, expired or expiring contracts, future incidents, late claims); auto-renewal and missing signature or governing-law warnings; duplicate detection (same file, or same invoice/claim/PO number). |
| **Route** | Editable priority-ordered rules (e.g. *invoice and total > 10,000 → finance-approval*). Documents that fail validation or have low confidence go to review queues. |
| **Compare** | Field-by-field and redlined text comparison, e.g. contract v1 against v2. Invoice ↔ purchase-order matching on PO number, vendor and amount. |
| **Review** | Edit fields, reclassify, re-validate, approve (approving over errors needs a comment) or reject (needs a reason). |
| **Export** | Per-document JSON or CSV, and a CSV of the whole document list. |
| **Audit** | Upload, processing, every field change (before and after values), approvals, rejections and rule changes. |

## Costs nothing to run

DocuMind needs no paid service. The default engine and the OCR both run on your own machine or server.
The Claude engine is an optional extra for teams that want it.

## Quick start

Needs Python 3.10 or later.

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py                     # http://127.0.0.1:8000
```

Open http://127.0.0.1:8000, go to Upload and click **Try with sample documents**, or drop in your own files.
The API is documented interactively at http://127.0.0.1:8000/docs.

### Reading scans and photos (free OCR)

Install the free Tesseract program once:

- Windows: `winget install UB-Mannheim.TesseractOCR` (or the installer from https://github.com/UB-Mannheim/tesseract/wiki)
- macOS: `brew install tesseract`
- Debian/Ubuntu: `sudo apt-get install tesseract-ocr`

Restart DocuMind. The sidebar should then show **OCR: on**. If Tesseract is installed somewhere unusual,
set `TESSERACT_CMD` to the full path of the `tesseract` program. Without Tesseract, scans are sent to the
manual-review queue with a note explaining why.

## Deploy for free (Render)

The repository includes a `Dockerfile` (with Tesseract built in) and a `render.yaml` blueprint for
Render's free tier.

1. Put the code on GitHub: create an empty repository at https://github.com/new, then run
   `git remote add origin https://github.com/<you>/<repo>.git` and `git push -u origin HEAD:main`.
2. Sign up at https://render.com with your GitHub account (no card needed for the free tier).
3. In Render choose **New → Blueprint**, pick the repository, and click **Apply**. The first build takes a few minutes.
4. Open the URL Render gives you (`https://documind-ai-xxxx.onrender.com`).
5. The blueprint protects the API with a random key. Find `DOCUMIND_API_KEY` under the service's
   **Environment** tab; the web app asks for it on first visit. To make the demo open to anyone with the link,
   delete that variable.

Free-tier limits you should know about:

- **Data is temporary.** Render's free disk is wiped whenever the service restarts, redeploys or goes to sleep,
  so uploaded documents and edits disappear. The app shows a banner saying so. Use it for demos, not real records.
- **It sleeps.** After 15 minutes without visitors it spins down; the next visit takes about a minute to wake it.
- **It's slow at OCR.** The free instance has 0.1 CPU: text documents take a second or two, scanned pages around 30 seconds each.
- 750 free instance hours a month, which is enough for one service running all month.

The same image runs anywhere that runs Docker: `docker build -t documind . && docker run -p 8000:8000 documind`.

## AI engines

DocuMind has two engines behind one interface:

- **Claude** (`claude-opus-5-5`, optional and paid; install with `pip install -r requirements-claude.txt`)
  is used automatically when Anthropic credentials are available.
  It classifies in one call and extracts in a second, both with strict JSON-schema structured outputs.
  Documents with no text layer (scans, photos) are sent to Claude as PDF or image blocks.
  Server-side refusal fallback is turned on. If a Claude call fails, the document is processed by
  the rule engine instead, and the document page says so.
- **Offline rule engine** (free, the default) is used when no credentials are set. It is deterministic, needs no
  network, and handles clearly laid-out documents well. Scans and photos are first turned into text with Tesseract OCR.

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
| `DOCUMIND_OCR` | `on` | Set to `off` to disable OCR |
| `DOCUMIND_OCR_MAX_PAGES` | `20` | Most pages OCR'd per document |
| `TESSERACT_CMD` | *(auto)* | Path to the `tesseract` program if it isn't found automatically |
| `DOCUMIND_EPHEMERAL` | *(unset)* | `true` shows a "data is temporary" banner (set by `render.yaml`) |
| `DOCUMIND_SAMPLES_DIR` | `./samples` | Documents loaded by **Try with sample documents** |
| `PORT`, `HOST` | `8000`, `127.0.0.1` | Server address (`run.py`) |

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
- `test_ocr.py`: scan handling with and without OCR, OCR failures, and real Tesseract extraction of a scanned
  invoice image and an image-only claim PDF (these two run where Tesseract is installed, e.g. in the Docker image).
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
  ocr.py             free Tesseract OCR for scans and photos
  static/            web app (no build step)
samples/             sample documents, including scans (regenerate: python scripts/make_samples.py)
scripts/make_samples.py
tests/
Dockerfile, render.yaml
```

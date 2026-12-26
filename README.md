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

## Deploy for free on Oracle Cloud (always on)

Oracle Cloud's **Always Free** tier gives you a real server that never sleeps, and its disk is permanent,
so documents, edits and the audit log are kept. The repository includes everything needed: a `Dockerfile`
with Tesseract built in, `docker-compose.yml` (DocuMind plus Caddy for automatic HTTPS), and `deploy/setup.sh`,
which installs it all with one command. You don't need to buy a domain: the setup uses a free
`<your-ip>.sslip.io` address with a real HTTPS certificate.

### 1. Create the free server (about 10 minutes, once)

1. Sign up at https://www.oracle.com/cloud/free/. Oracle asks for a card to verify your identity; Always Free
   resources are not charged. Choose your **home region** carefully, because it can't be changed later.
2. In the Oracle console open **Compute → Instances → Create instance**:
   - **Image:** Canonical Ubuntu 24.04 (22.04 also works).
   - **Shape:** *Ampere* `VM.Standard.A1.Flex` with 1 OCPU and 6 GB memory (marked "Always Free-eligible").
     If Oracle says it is **out of capacity**, try another availability domain, or pick the AMD
     `VM.Standard.E2.1.Micro` shape instead; DocuMind runs fine in its 1 GB of memory.
   - **Networking:** keep "Assign a public IPv4 address" ticked.
   - **SSH keys:** choose "Generate a key pair" and **download the private key**. You need it to log in.
   - Click **Create** and note the server's **public IP address**.
3. Open the web ports. Go to **Networking → Virtual cloud networks → (your network) → Security Lists →
   Default Security List → Add Ingress Rules**, and add two rules with source `0.0.0.0/0`, protocol TCP,
   destination port `80`, then the same for port `443`.

### 2. Install DocuMind on it (one command)

Log in from Windows PowerShell, macOS or Linux (replace the key path and IP):

```bash
ssh -i path/to/ssh-key.key ubuntu@<public-ip>
```

On the server, run:

```bash
curl -fsSL https://raw.githubusercontent.com/usmanmasud/DocuMind-AI-Intelligent-document-processing/main/deploy/setup.sh -o setup.sh
bash setup.sh
```

**If your GitHub repository is private**, the server needs read access. Create a token at
https://github.com/settings/personal-access-tokens/new (fine-grained, *Only select repositories* → this repo,
*Repository permissions → Contents: Read-only*), copy `deploy/setup.sh` to the server
(`scp -i path/to/ssh-key.key deploy/setup.sh ubuntu@<public-ip>:`), then run:

```bash
REPO_URL=https://<github-username>:<token>@github.com/usmanmasud/DocuMind-AI-Intelligent-document-processing.git bash setup.sh
```

The first build takes 5 to 10 minutes. When it finishes, the script prints your address
(`https://<ip-with-dashes>.sslip.io`) and an **API key**. Open the address and enter the key when asked.
Anyone you share the address with also needs the key.

Options: `bash setup.sh --domain docs.example.com` uses your own domain (point its DNS A record at the
server first); `bash setup.sh --http-only` serves plain HTTP on port 80.

### 3. Day-to-day

| Task | Command (on the server) |
|---|---|
| Deploy the latest code from GitHub | `bash /opt/documind/deploy/update.sh` |
| Back up documents and database | `bash /opt/documind/deploy/backup.sh` (writes a dated `.tar.gz`) |
| See the API key and address | `sudo cat /opt/documind/.env` |
| Look at logs | `cd /opt/documind && sudo docker compose logs -f documind` |
| Restart | `cd /opt/documind && sudo docker compose restart` |

DocuMind restarts automatically if it crashes or the server reboots. Updates keep your data and API key.

Notes:

- Oracle may reclaim Always Free servers that sit almost completely idle for a long time. Check Oracle's
  current Always Free terms. Upgrading the account to *Pay As You Go* is commonly used to avoid this; it
  still costs nothing as long as you stay within the Always Free limits.
- Keep regular backups (`backup.sh`) and copy them off the server, e.g. with `scp`.

The same setup works on any Ubuntu server with Docker, and the image alone runs anywhere:
`docker build -t documind . && docker run -p 8000:8000 documind`.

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
| `DOCUMIND_EPHEMERAL` | *(unset)* | `true` shows a "data is temporary" banner, for hosts whose disk is wiped on restart |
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
Dockerfile, docker-compose.yml
deploy/              setup.sh (one-command server install), update.sh, backup.sh, Caddyfile
```

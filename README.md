# DocuMind AI — Intelligent document processing

DocuMind reads business documents, works out what they are, extracts the data that matters, checks it
against business rules, and routes each document to the right work queue. Reviewers then correct,
approve or reject documents in a web app, with every action recorded in an audit log.

It is a multi-user web service: each company signs up for its own private **workspace**, invites its
team with a role (owner, admin, reviewer or viewer), and can connect other systems with API keys.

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
| **Audit** | Sign-ins, uploads, processing, every field change (before and after values), approvals, rejections, team and rule changes, each with the person's name. |
| **Accounts** | Sign-up and sign-in; private workspaces per company; invite links; roles; admin-issued password-reset links (no email server needed); per-workspace API keys and storage limits. |

### Accounts and roles

| Role | Can |
|---|---|
| Owner | Everything, including managing admins and other owners. Whoever creates the workspace. |
| Admin | Invite and manage teammates, edit routing rules, create API keys, delete documents. |
| Reviewer | Upload, correct, approve and reject documents; compare and export. |
| Viewer | Read-only access to documents, queues and reports; export. |

There is no email server, so invitations and password resets are **links** an admin copies and sends
(the app offers *Send by email* and *Send on WhatsApp* buttons). If the owner forgets their own password,
run on the server: `python -m documind.admin reset-link owner@example.com --base https://your-site`.

Security: passwords are hashed with scrypt; sessions are HttpOnly, SameSite cookies stored only as hashes;
sign-in attempts are rate-limited; requests from other sites are refused; every query is scoped to the
caller's workspace.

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

## Deploy for free on PythonAnywhere (no card, always on)

PythonAnywhere's free **Beginner** plan needs no credit card. It gives you one website at
`https://<username>.pythonanywhere.com` that doesn't go to sleep, and 512 MB of permanent storage
(DocuMind uses about 110 MB, which leaves roughly 400 MB for documents). `deploy/pythonanywhere.sh` sets
it all up with one command.

Things to know first:

- PythonAnywhere runs FastAPI apps such as DocuMind as an **experimental** feature. It works today, but
  PythonAnywhere may change how it works, or its free terms.
- Free accounts may not have the Tesseract OCR program. If yours doesn't, the setup says so: scanned images
  and image-only PDFs go to the manual-review queue, while normal PDFs, Word, CSV and text files work fully.
- Uploads are limited to 10 MB per file to protect the free storage. Change `DOCUMIND_MAX_UPLOAD_MB` in
  `~/.documind.env` and run the setup again if you need more.

### 1. Create the account (once)

1. Sign up at https://www.pythonanywhere.com/registration/register/beginner/ . Your username becomes your
   web address.
2. Open **Account → API token** and click **Create a new API token**. The setup needs it to publish the
   website; you don't need to copy it.

### 2. Install DocuMind (one command)

Open **Consoles → Bash** and run:

```bash
curl -fsSL https://raw.githubusercontent.com/usmanmasud/DocuMind-AI-Intelligent-document-processing/main/deploy/pythonanywhere.sh -o pa.sh
bash pa.sh
```

**If your GitHub repository is private**, the `curl` line fails with `404`. Create a read-only token at
https://github.com/settings/personal-access-tokens/new (fine-grained, *Only select repositories* → this repo,
*Repository permissions → Contents: Read-only*), then run this instead (replace `<github-username>` and
`<token>`):

```bash
export REPO_URL=https://<github-username>:<token>@github.com/usmanmasud/DocuMind-AI-Intelligent-document-processing.git
git clone -q --depth 1 "$REPO_URL" ~/documind && bash ~/documind/deploy/pythonanywhere.sh
```

On an EU account (`eu.pythonanywhere.com`), put `DOMAIN=<username>.eu.pythonanywhere.com` in front of
`bash`.

The setup takes a few minutes, then prints your address. **Open it straight away and create the first
account**: you become the owner of the first workspace (it also takes over any documents uploaded before
accounts existed). Then invite your team from the **Team** page.

Anyone can create their own workspace from the home page. To allow invited people only, run the setup
with `SIGNUP=invite` in front of `bash`. Each workspace may store 50 MB of files by default
(`QUOTA_MB=100` changes it), because the free plan has 512 MB in total.

### 3. Day-to-day

| Task | Command (in a PythonAnywhere Bash console) |
|---|---|
| Deploy the latest code from GitHub | `cd ~/documind && git pull && bash deploy/pythonanywhere.sh` |
| Restart the website | `pa website reload --domain $USER.pythonanywhere.com` |
| List accounts | `cd ~/documind && DOCUMIND_DATA_DIR=~/documind-data ~/.virtualenvs/documind/bin/python -m documind.admin users` |
| Owner forgot their password | `cd ~/documind && DOCUMIND_DATA_DIR=~/documind-data ~/.virtualenvs/documind/bin/python -m documind.admin reset-link you@example.com --base https://$USER.pythonanywhere.com` |
| Back up documents and database | `tar czf ~/documind-backup.tar.gz -C ~ documind-data`, then download it from the **Files** tab |

Notes:

- PythonAnywhere asks free users to log in now and then to keep their website running. If they email you
  that your site will be disabled, log in and follow the link to extend it; your data is kept.
- Keep a backup now and then, especially before big changes.

Hugging Face Spaces were tried too: running Docker apps on their free hardware now needs a paid PRO
subscription. If you have PRO, `python deploy/push_to_hf.py` publishes there, with data saved to a private
dataset (see `documind/persist.py`).

## Alternative: Google Cloud free server (always on, needs a card)

Google Cloud's **Free Tier** includes one small `e2-micro` server that never sleeps, with a permanent
30 GB disk, so documents, edits and the audit log are kept. The repository includes everything needed: a
`Dockerfile` with Tesseract built in, `docker-compose.yml` (DocuMind plus Caddy for automatic HTTPS), and
`deploy/setup.sh`, which installs it all with one command. You don't need to buy a domain: the setup uses a
free `<your-ip>.sslip.io` address with a real HTTPS certificate.

### 1. Create the free server (about 10 minutes, once)

1. Sign up at https://cloud.google.com/free. Google asks for a card to verify your identity.
   The free server is not charged as long as you stay within the limits below.
2. Open **Compute Engine → VM instances** (click **Enable** if asked), then **Create instance**, and set
   exactly these. Anything else can cost money:
   - **Region:** `us-central1` (Iowa), `us-west1` (Oregon) or `us-east1` (South Carolina). Only these three are free.
   - **Machine type:** series **E2**, type **`e2-micro`** (2 vCPU, 1 GB memory).
   - **Boot disk → Change:** **Ubuntu 24.04 LTS** (x86/64), disk type **Standard persistent disk**
     (not "Balanced", which is charged), size **30 GB**.
   - **Firewall:** tick **Allow HTTP traffic** and **Allow HTTPS traffic**.
   - Click **Create** and note the server's **External IP**.
3. Recommended: in **Billing → Budgets & alerts**, create a budget of $1 so Google emails you if anything
   ever starts costing money.

### 2. Install DocuMind on it (one command)

In the VM list, click **SSH** next to your server. A terminal opens in your browser; no key files needed.
Run:

```bash
curl -fsSL https://raw.githubusercontent.com/usmanmasud/DocuMind-AI-Intelligent-document-processing/main/deploy/setup.sh -o setup.sh
bash setup.sh
```

**If your GitHub repository is private**, the command above fails with `404`, because the server needs
read access. Create a token at https://github.com/settings/personal-access-tokens/new (fine-grained,
*Only select repositories* → this repo, *Repository permissions → Contents: Read-only*), then run this
instead (replace `<github-username>` and `<token>`):

```bash
export REPO_URL=https://<github-username>:<token>@github.com/usmanmasud/DocuMind-AI-Intelligent-document-processing.git
git clone -q "$REPO_URL" documind-src && bash documind-src/deploy/setup.sh
```

The first build takes 10 to 15 minutes on the small server. When it finishes, the script prints your address
(`https://<ip-with-dashes>.sslip.io`). Open it and create the first account.

Options: `bash setup.sh --domain docs.example.com` uses your own domain (point its DNS A record at the
server first); `bash setup.sh --http-only` serves plain HTTP on port 80.

### 3. Day-to-day

| Task | Command (on the server) |
|---|---|
| Deploy the latest code from GitHub | `bash /opt/documind/deploy/update.sh` |
| Back up documents and database | `bash /opt/documind/deploy/backup.sh` (writes a dated `.tar.gz`) |
| See the settings and address | `sudo cat /opt/documind/.env` |
| Look at logs | `cd /opt/documind && sudo docker compose logs -f documind` |
| Restart | `cd /opt/documind && sudo docker compose restart` |

DocuMind restarts automatically if it crashes or the server reboots. Updates keep your data and accounts.

Notes:

- Free-tier terms change from time to time. Check https://cloud.google.com/free/docs/free-cloud-features
  before creating the server, and look at **Billing** after a few days to confirm the charge is $0.
- The free outbound traffic allowance is small (about 1 GB a month). That is plenty for a team uploading and
  reviewing documents, but not for serving large files to many people.
- If you **stop** the server and start it again, Google may give it a new IP address, which changes the
  sslip.io address. Run `bash /opt/documind/deploy/setup.sh` again to switch to the new address (data and
  accounts are kept). Restarting with **Reset** or a normal reboot keeps the address.
- Keep regular backups (`backup.sh`). To download one, use the SSH window's **Download file** button
  (gear or upload/download icon at the top) and enter the backup's full path.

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
| `DOCUMIND_SIGNUP` | `open` | `open`: anyone can create a workspace. `invite`: only the first account; everyone else needs an invite |
| `DOCUMIND_WORKSPACE_QUOTA_MB` | `200` | File storage each workspace may use |
| `DOCUMIND_SESSION_DAYS` | `30` | How long a sign-in lasts |
| `DOCUMIND_MAX_UPLOAD_MB` | `25` | Per-file upload limit |
| `DOCUMIND_OCR` | `on` | Set to `off` to disable OCR |
| `DOCUMIND_OCR_MAX_PAGES` | `20` | Most pages OCR'd per document |
| `TESSERACT_CMD` | *(auto)* | Path to the `tesseract` program if it isn't found automatically |
| `DOCUMIND_EPHEMERAL` | *(unset)* | `true` shows a "data is temporary" banner, for hosts whose disk is wiped on restart |
| `DOCUMIND_HF_DATASET` | *(unset)* | Private Hugging Face dataset (`user/name`) where data is saved and restored |
| `DOCUMIND_HF_TOKEN` | `HF_TOKEN` | Write token for that dataset |
| `DOCUMIND_SYNC_INTERVAL` | `60` | Seconds between saves to the dataset |
| `DOCUMIND_SAMPLES_DIR` | `./samples` | Documents loaded by **Try with sample documents** |
| `PORT`, `HOST` | `8000`, `127.0.0.1` | Server address (`run.py`) |

## API overview

Every route except `/api/health`, `/api/doc-types` and `/api/roles` needs a signed-in session (the web
app) or a workspace API key in the `X-API-Key` header (create one under **Settings**; keys have Reviewer
permissions). Interactive reference: `/docs`.

```
POST   /api/documents                  upload one or more files (multipart field "files"); processed in the background
GET    /api/documents                  list; filters: status, queue, doc_type, q, limit, offset
GET    /api/documents/{id}             full record: text, fields, confidence, validation, queue
PATCH  /api/documents/{id}             {"doc_type"?, "fields"?}: re-validates and re-routes
POST   /api/documents/{id}/approve     {"comment"}  (required when checks failed)
POST   /api/documents/{id}/reject      {"comment"}  (required)
POST   /api/documents/{id}/reprocess
GET    /api/documents/{id}/file        original file
GET    /api/documents/{id}/export      ?format=json|csv
GET    /api/documents/{id}/audit
DELETE /api/documents/{id}             admins only
POST   /api/compare                    {"a": id, "b": id}
GET    /api/queues | /api/stats | /api/audit | /api/export.csv
GET    /api/rules   POST /api/rules   PUT/DELETE /api/rules/{id}   POST /api/rules/test (dry run)

POST   /api/auth/signup | /api/auth/login | /api/auth/logout      GET/PATCH /api/me   POST /api/me/password
GET    /api/team   POST /api/team/invites   PATCH /api/team/members/{id}   POST /api/team/members/{id}/reset-link
GET/POST /api/links/invite/{token}   GET/POST /api/links/reset/{token}
PATCH  /api/workspace   GET/POST /api/api-keys   DELETE /api/api-keys/{id}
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
  db.py              SQLite: workspaces, users, sessions, documents, rules, audit log
  auth.py            password hashing, tokens, roles, rate limiting
  admin.py           server-side commands (list accounts, owner password-reset link)
  text_extract.py    PDF/DOCX/CSV/text extraction
  ocr.py             free Tesseract OCR for scans and photos
  static/            web app (no build step)
samples/             sample documents, including scans (regenerate: python scripts/make_samples.py)
scripts/make_samples.py
tests/
Dockerfile, docker-compose.yml
deploy/              pythonanywhere.sh + pythonanywhere_app.py (PythonAnywhere), push_to_hf.py (Hugging Face),
                     setup.sh (one-command server install),
                     update.sh, backup.sh, Caddyfile
```

#!/usr/bin/env bash
# Install or update DocuMind AI on a free PythonAnywhere account. Run it in a PythonAnywhere Bash console:
#
#   curl -fsSL https://raw.githubusercontent.com/usmanmasud/DocuMind-AI-Intelligent-document-processing/main/deploy/pythonanywhere.sh -o pa.sh
#   bash pa.sh
#
# Private repository: REPO_URL=https://<user>:<token>@github.com/<owner>/<repo>.git bash pa.sh
# EU accounts:        DOMAIN=<username>.eu.pythonanywhere.com bash pa.sh
# Safe to run again: it updates the code and keeps your documents, settings and API key.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/usmanmasud/DocuMind-AI-Intelligent-document-processing.git}"
APP_DIR="${APP_DIR:-$HOME/documind}"
VENV="${VENV:-$HOME/.virtualenvs/documind}"
DATA_DIR="${DATA_DIR:-$HOME/documind-data}"
ENV_FILE="${ENV_FILE:-$HOME/.documind.env}"
DOMAIN="${DOMAIN:-${USER}.pythonanywhere.com}"
PA="${PA_CMD:-pa}"

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

say "Fetching DocuMind into $APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" pull --ff-only -q
else
  git clone -q --depth 1 "$REPO_URL" "$APP_DIR"
fi

PYTHON=""
for v in 3.13 3.12 3.11 3.10; do
  if command -v "python$v" >/dev/null 2>&1; then PYTHON="python$v"; break; fi
done
[[ -n "$PYTHON" ]] || { echo "Python 3.10 or later not found." >&2; exit 1; }

say "Installing Python packages with $PYTHON (a few minutes the first time)"
[[ -x "$VENV/bin/python" ]] || "$PYTHON" -m venv "$VENV"
# The Hugging Face library is only for Hugging Face hosting; leave it out to save disk space.
grep -v -i '^huggingface' "$APP_DIR/requirements.txt" > "$APP_DIR/.requirements-pa.txt"
"$VENV/bin/pip" install -q --no-cache-dir --upgrade pip >/dev/null
"$VENV/bin/pip" install -q --no-cache-dir -r "$APP_DIR/.requirements-pa.txt"
command -v "$PA" >/dev/null 2>&1 || "$PYTHON" -m pip install -q --user --no-cache-dir --upgrade pythonanywhere

say "Writing settings to $ENV_FILE"
API_KEY=""
[[ -f "$ENV_FILE" ]] && API_KEY="$(grep -E '^DOCUMIND_API_KEY=' "$ENV_FILE" | cut -d= -f2- || true)"
API_KEY="${API_KEY:-$("$VENV/bin/python" -c 'import secrets; print(secrets.token_hex(16))')}"
mkdir -p "$DATA_DIR"
umask 077
cat > "$ENV_FILE" <<ENV
DOCUMIND_API_KEY=$API_KEY
DOCUMIND_ENGINE=rules
DOCUMIND_DATA_DIR=$DATA_DIR
DOCUMIND_MAX_UPLOAD_MB=10
ENV
umask 022

say "Checking that the app starts"
"$VENV/bin/python" -c "import sys; sys.path.insert(0, '$APP_DIR/deploy'); import pythonanywhere_app" >/dev/null

COMMAND="$VENV/bin/uvicorn --app-dir $APP_DIR/deploy --uds \${DOMAIN_SOCKET} pythonanywhere_app:app"
export PATH="$HOME/.local/bin:$PATH"
say "Publishing the website $DOMAIN"
if "$PA" website create --domain "$DOMAIN" --command "$COMMAND"; then
  :
else
  echo "(The website already exists; reloading it with the new code.)"
  "$PA" website reload --domain "$DOMAIN"
fi

OCR="no: scanned images go to the manual-review queue"
command -v tesseract >/dev/null 2>&1 && OCR="yes ($(tesseract --version 2>&1 | head -1))"

cat <<DONE

DocuMind AI is live.

  Address : https://$DOMAIN
  API key : $API_KEY     (the web app asks for it on first visit)
  Reads scans (OCR): $OCR

Your documents are stored in $DATA_DIR and kept permanently.
Update after pushing new code to GitHub:  bash $APP_DIR/deploy/pythonanywhere.sh
DONE

#!/usr/bin/env bash
# Install or update DocuMind AI on a free PythonAnywhere account. Run it in a PythonAnywhere Bash console:
#
#   curl -fsSL https://raw.githubusercontent.com/usmanmasud/DocuMind-AI-Intelligent-document-processing/main/deploy/pythonanywhere.sh -o pa.sh
#   bash pa.sh
#
# Private repository: REPO_URL=https://<user>:<token>@github.com/<owner>/<repo>.git bash pa.sh
# EU accounts:        DOMAIN=<username>.eu.pythonanywhere.com bash pa.sh
# Invite-only:        SIGNUP=invite bash pa.sh   (only the first account can sign up; others need an invite)
# Safe to run again: it updates the code and keeps your documents and accounts.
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
  # Run the freshly pulled copy of this script, not the one bash already started reading.
  if [[ -z "${DOCUMIND_PA_REEXEC:-}" ]]; then
    export DOCUMIND_PA_REEXEC=1
    exec bash "$APP_DIR/deploy/pythonanywhere.sh" "$@"
  fi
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
mkdir -p "$DATA_DIR"
umask 077
# Free accounts have 512 MB in total, so each workspace gets a modest share by default.
cat > "$ENV_FILE" <<ENV
DOCUMIND_ENGINE=rules
DOCUMIND_DATA_DIR=$DATA_DIR
DOCUMIND_MAX_UPLOAD_MB=${MAX_UPLOAD_MB:-10}
DOCUMIND_SIGNUP=${SIGNUP:-open}
DOCUMIND_WORKSPACE_QUOTA_MB=${QUOTA_MB:-50}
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

USERS="$(cd "$APP_DIR" && DOCUMIND_DATA_DIR="$DATA_DIR" "$VENV/bin/python" -m documind.admin users 2>/dev/null | grep -c @ || true)"

cat <<DONE

DocuMind AI is live.

  Address : https://$DOMAIN
  Accounts: ${USERS:-0} so far$( [[ "${USERS:-0}" == 0 ]] && printf '  ->  open the address now and create the first account (you become the owner)')
  Sign-ups: ${SIGNUP:-open} (re-run with SIGNUP=invite to allow invited people only)
  Reads scans (OCR): $OCR

Your documents are stored in $DATA_DIR and kept permanently.
Update after pushing new code to GitHub:  bash $APP_DIR/deploy/pythonanywhere.sh
Forgot the owner password?  cd $APP_DIR && DOCUMIND_DATA_DIR=$DATA_DIR $VENV/bin/python -m documind.admin reset-link you@example.com --base https://$DOMAIN
DONE

#!/usr/bin/env bash
# Pull the latest DocuMind code and restart it. Data and settings are kept.
set -euo pipefail
APP_DIR="${APP_DIR:-/opt/documind}"
SUDO=""; [[ $EUID -ne 0 ]] && SUDO="sudo"
cd "$APP_DIR"
$SUDO git pull --ff-only
$SUDO docker compose up -d --build
$SUDO docker image prune -f >/dev/null
echo "DocuMind updated."

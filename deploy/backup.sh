#!/usr/bin/env bash
# Copy DocuMind's database and uploaded files to a dated .tar.gz in the current folder.
set -euo pipefail
APP_DIR="${APP_DIR:-/opt/documind}"
SUDO=""; [[ $EUID -ne 0 ]] && SUDO="sudo"
OUT="$PWD/documind-backup-$(date +%Y%m%d-%H%M%S).tar.gz"
cd "$APP_DIR"
# Consistent copy of the SQLite database even while the app is running.
$SUDO docker compose exec -T documind python -c "import sqlite3; s=sqlite3.connect('/app/data/documind.db'); d=sqlite3.connect('/app/data/backup.db'); s.backup(d); d.close()"
$SUDO docker compose exec -T documind tar czf - -C /app/data backup.db uploads > "$OUT"
$SUDO docker compose exec -T documind rm -f /app/data/backup.db
echo "Backup written to $OUT"

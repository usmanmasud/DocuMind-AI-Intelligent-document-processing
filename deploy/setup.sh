#!/usr/bin/env bash
# Install and start DocuMind AI on a fresh Ubuntu server (e.g. a Google Cloud free e2-micro VM).
#
#   curl -fsSL https://raw.githubusercontent.com/usmanmasud/DocuMind-AI-Intelligent-document-processing/main/deploy/setup.sh -o setup.sh
#   bash setup.sh                    # HTTPS at https://<your-ip>.sslip.io (free, no domain needed)
#   bash setup.sh --domain docs.example.com   # HTTPS on your own domain (point its DNS at the server first)
#   bash setup.sh --http-only        # plain HTTP on port 80
#
# Safe to run again: it updates the code and keeps your data, settings and API key.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/usmanmasud/DocuMind-AI-Intelligent-document-processing.git}"
APP_DIR="${APP_DIR:-/opt/documind}"
DOMAIN=""
HTTP_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:?--domain needs a value}"; shift 2 ;;
    --http-only) HTTP_ONLY=1; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
SUDO=""; [[ $EUID -ne 0 ]] && SUDO="sudo"

# Small free servers (1 GB memory) can run out of memory while building; add 2 GB of swap once.
MEM_KB="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
if [[ "$MEM_KB" -lt 2000000 ]] && ! $SUDO swapon --show | grep -q .; then
  say "Adding 2 GB of swap (this server has little memory)"
  if { $SUDO fallocate -l 2G /swapfile || $SUDO dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none; } &&
     $SUDO chmod 600 /swapfile && $SUDO mkswap /swapfile >/dev/null && $SUDO swapon /swapfile; then
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | $SUDO tee -a /etc/fstab >/dev/null
  else
    echo "Could not add swap; continuing without it." >&2
    $SUDO rm -f /swapfile
  fi
fi

say "Installing Docker, Git and firewall tools"
$SUDO apt-get update -qq
$SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io docker-compose-v2 git curl openssl iptables-persistent >/dev/null
$SUDO systemctl enable --now docker >/dev/null

say "Opening ports 80 and 443 in the server's firewall"
# Some providers' Ubuntu images (e.g. Oracle) block everything except SSH with iptables; allow the web ports.
for port in 80 443; do
  if ! $SUDO iptables -C INPUT -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null; then
    $SUDO iptables -I INPUT -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT
  fi
done
$SUDO netfilter-persistent save >/dev/null 2>&1 || true

say "Fetching DocuMind into $APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
  $SUDO git -C "$APP_DIR" pull --ff-only -q
else
  $SUDO git clone -q "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"

say "Writing settings"
ENV_FILE="$APP_DIR/.env"
if [[ -f "$ENV_FILE" ]]; then
  # Keep the existing API key so users don't have to re-enter it.
  API_KEY="$(grep -E '^DOCUMIND_API_KEY=' "$ENV_FILE" | cut -d= -f2- || true)"
fi
API_KEY="${API_KEY:-$(openssl rand -hex 16)}"

PUBLIC_IP="$(curl -fsS --max-time 10 https://api.ipify.org || true)"
if [[ -n "$DOMAIN" ]]; then
  SITE_ADDRESS="$DOMAIN"
elif [[ $HTTP_ONLY -eq 1 ]]; then
  SITE_ADDRESS=":80"
else
  if [[ ! "$PUBLIC_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Could not detect the public IP address. Re-run with --domain <name> or --http-only." >&2
    exit 1
  fi
  SITE_ADDRESS="${PUBLIC_IP//./-}.sslip.io"   # sslip.io maps this name to the IP, so HTTPS works without a domain
fi

$SUDO tee "$ENV_FILE" >/dev/null <<ENV
DOCUMIND_API_KEY=$API_KEY
SITE_ADDRESS=$SITE_ADDRESS
DOCUMIND_ENGINE=rules
ENV
$SUDO chmod 600 "$ENV_FILE"

say "Building and starting DocuMind (the first build takes a few minutes)"
$SUDO docker compose up -d --build

say "Waiting for DocuMind to answer"
for _ in $(seq 1 60); do
  if $SUDO docker compose exec -T documind python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" >/dev/null 2>&1; then
    READY=1; break
  fi
  sleep 3
done
if [[ "${READY:-0}" != 1 ]]; then
  echo "DocuMind did not start. Logs:" >&2
  $SUDO docker compose logs --tail 50 documind >&2
  exit 1
fi

if [[ "$SITE_ADDRESS" == ":80" ]]; then URL="http://${PUBLIC_IP:-<server-ip>}"; else URL="https://$SITE_ADDRESS"; fi
cat <<DONE

DocuMind AI is running.

  Address : $URL
  API key : $API_KEY     (the web app asks for it on first visit)

If the address doesn't load, check that the provider's firewall allows ports 80 and 443
(Google Cloud: tick "Allow HTTP traffic" and "Allow HTTPS traffic" on the VM; see README).
HTTPS certificates can take a minute to be issued after the first start.

Update later:  bash $APP_DIR/deploy/update.sh
Back up data:  bash $APP_DIR/deploy/backup.sh
DONE

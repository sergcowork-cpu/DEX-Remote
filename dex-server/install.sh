#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || { echo "Run: sudo bash install.sh"; exit 1; }
grep -q '24.04' /etc/os-release || { echo "Ubuntu 24.04 required"; exit 1; }
command -v docker >/dev/null && docker compose version >/dev/null || { echo "Install Docker Engine + Compose: https://docs.docker.com/engine/install/ubuntu/"; exit 1; }
if [[ ! -f .env ]]; then read -r -p "VPS public IP or DNS (no scheme): " host; [[ -n "$host" && "$host" != *"://"* && "$host" != */* ]] || exit 1; printf 'DEX_SERVER_HOST=%s\n' "$host" > .env; chmod 600 .env; fi
set -a; source .env; set +a
install -d -m 700 data backups
docker compose build access-manager
docker compose pull hbbs hbbr
docker compose up -d
docker compose ps
echo "Public key:"; for i in {1..20}; do [[ -s data/id_ed25519.pub ]] && break; sleep 1; done
[[ -s data/id_ed25519.pub ]] && cat data/id_ed25519.pub || echo "Not generated; inspect hbbs logs."
echo "Open TCP 21115,21116,21117 and UDP 21116. API 21120 is loopback-only for now. Do NOT expose 21120 or 8080."

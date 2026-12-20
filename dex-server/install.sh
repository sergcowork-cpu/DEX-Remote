#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
if [[ $EUID -ne 0 ]]; then echo "Run with: sudo bash install.sh"; exit 1; fi
if ! grep -qE '^(VERSION_ID="24\.04"|VERSION_ID="24\.04\.[0-9]+")' /etc/os-release; then
  echo "This installer targets Ubuntu 24.04. Detected: $(. /etc/os-release; echo "$PRETTY_NAME")"
  exit 1
fi
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "Docker Engine + Docker Compose plugin are required."
  echo "Install from the official Docker Ubuntu instructions:"
  echo "https://docs.docker.com/engine/install/ubuntu/"
  exit 1
fi
if [[ ! -f .env ]]; then
  read -r -p "VPS public IPv4 or DNS name (without https://): " host
  host="${host//[[:space:]]/}"
  if [[ -z "$host" || "$host" == *"://"* || "$host" == *"/"* ]]; then
    echo "Enter only a public IP or hostname, without scheme/path."; exit 1
  fi
  printf 'DEX_SERVER_HOST=%s\n' "$host" > .env
  chmod 600 .env
fi
set -a; source .env; set +a
if [[ -z "${DEX_SERVER_HOST:-}" ]]; then echo "DEX_SERVER_HOST is missing in .env"; exit 1; fi
install -d -m 700 data backups
chmod 700 data backups
docker compose pull
docker compose up -d
echo
echo "=== DEX Server status ==="
docker compose ps
echo
echo "=== Public server key ==="
if [[ -s data/id_ed25519.pub ]]; then cat data/id_ed25519.pub
else
  echo "Key has not appeared yet. Check logs with: sudo bash status.sh"
fi
echo
echo "Firewall: allow TCP 21115,21116,21117 and UDP 21116."
echo "Also open the same ports in your VPS provider firewall/security group."
echo "Keep data/id_ed25519 PRIVATE. Only id_ed25519.pub may be distributed."

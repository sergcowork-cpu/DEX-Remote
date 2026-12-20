#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
if [[ $EUID -ne 0 ]]; then echo "Run with: sudo bash status.sh"; exit 1; fi
docker compose ps
echo
docker compose logs --tail=80 hbbs hbbr
echo
if [[ -s data/id_ed25519.pub ]]; then
  echo "Public key:"
  cat data/id_ed25519.pub
else
  echo "Public key file not found: data/id_ed25519.pub"
fi

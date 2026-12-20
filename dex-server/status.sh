#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || { echo "Run: sudo bash status.sh"; exit 1; }
docker compose ps
docker compose logs --tail=60 hbbs hbbr access-manager
ss -lntup | grep -E '21115|21116|21117|21120|8080' || true
[[ -s data/id_ed25519.pub ]] && cat data/id_ed25519.pub || true

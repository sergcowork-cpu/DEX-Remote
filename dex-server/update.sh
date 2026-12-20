#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || { echo "Run: sudo bash update.sh"; exit 1; }
[[ -f .env && -x server-bin/hbbs && -x server-bin/hbbr ]] || { echo "Missing .env or server binaries"; exit 1; }
docker compose build
docker compose up -d
docker compose ps

#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
if [[ $EUID -ne 0 ]]; then echo "Run with: sudo bash update.sh"; exit 1; fi
[[ -f .env ]] || { echo ".env missing; run install.sh first"; exit 1; }
docker compose pull
docker compose up -d
docker compose ps

#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || exit 1
[[ -f .env ]] || { echo ".env missing"; exit 1; }
docker compose build access-manager
docker compose pull hbbs hbbr
docker compose up -d
docker compose ps

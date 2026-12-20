#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || exit 1
install -d -m 700 backups
f="backups/dex-server-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
tar --exclude=./backups -czf "$f" .env compose.yml data
chmod 600 "$f"; sha256sum "$f" > "$f.sha256"; chmod 600 "$f.sha256"
echo "Backup includes private key and database; store securely."

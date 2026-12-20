#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
if [[ $EUID -ne 0 ]]; then echo "Run with: sudo bash backup.sh"; exit 1; fi
[[ -f .env ]] || { echo ".env missing"; exit 1; }
install -d -m 700 backups
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
archive="backups/dex-server-$stamp.tar.gz"
tar --exclude='./backups' -czf "$archive" .env compose.yml data
chmod 600 "$archive"
sha256sum "$archive" > "$archive.sha256"
chmod 600 "$archive.sha256"
echo "Backup created: $archive"
echo "Contains private server key. Copy only to secure offline storage."

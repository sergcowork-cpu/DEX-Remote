#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
base=/opt/dex-remote
services=(dex-remote-access dex-remote-hbbs dex-remote-hbbr)
[[ $EUID == 0 ]] || exit 1
case $1 in
  status)
    for service in "${services[@]}"; do systemctl is-active "$service"; done
    for attempt in {1..15}; do
      if python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:21120/v1/policy",timeout=2).close()' 2>/dev/null; then
        exit 0
      fi
      sleep 1
    done
    exit 1
    ;;
  backup)
    install -d -m 700 "$base/backups"
    file=$(mktemp "$base/backups/native-XXXXXXXX.tar.gz")
    systemctl is-active --quiet dex-remote-access
    systemctl is-active --quiet dex-remote-hbbs
    systemctl is-active --quiet dex-remote-hbbr
    trap 'systemctl start "${services[@]}"' EXIT
    systemctl stop dex-remote-hbbs dex-remote-hbbr
    systemctl stop dex-remote-access
    tar -czf "$file" -C "$base" bin data access_manager.py server.env
    systemctl start "${services[@]}"
    trap - EXIT
    sha256sum "$file" > "$file.sha256"
    python3 "$(dirname "$0")/native_restore.py" verify "$file" >&2
    echo "$file"
    ;;
  verify|restore)
    python3 "$(dirname "$0")/native_restore.py" "$1" "$2"
    ;;
  *) echo "Use status, backup, verify ARCHIVE or restore ARCHIVE" >&2; exit 2 ;;
esac

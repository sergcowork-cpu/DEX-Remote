#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
base=/opt/dex-remote
services=(dex-remote-access dex-remote-hbbs dex-remote-hbbr)
[[ $EUID == 0 ]] || exit 1
case $1 in
  status)
    for service in "${services[@]}"; do systemctl is-active "$service"; done
    python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:21120/v1/policy",timeout=2).close()'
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
    echo "$file"
    ;;
  verify)
    [[ -f "$2" && -f "$2.sha256" ]]
    read -r expected _ < "$2.sha256"
    [[ "$expected" == "$(sha256sum -- "$2" | cut -d' ' -f1)" ]]
    python3 - "$2" <<'PY'
import sys, tarfile
from pathlib import PurePosixPath
required = {"bin/hbbs", "bin/hbbr", "access_manager.py", "server.env", "data/id_ed25519", "data/id_ed25519.pub"}
seen = set()
with tarfile.open(sys.argv[1], "r:gz") as archive:
    for entry in archive:
        path = PurePosixPath(entry.name)
        if (not path.parts or path.parts[0] not in {"bin","data","access_manager.py","server.env"}
                or ".." in path.parts or path in seen or not (entry.isfile() or entry.isdir())):
            sys.exit("Unsafe archive entry")
        seen.add(path)
        if entry.isfile() and entry.size:
            required.discard(str(path))
if required:
    sys.exit("Incomplete archive")
print("OK")
PY
    ;;
  *) echo "Use status, backup or verify ARCHIVE" >&2; exit 2 ;;
esac

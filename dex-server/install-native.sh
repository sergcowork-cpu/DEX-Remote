#!/usr/bin/env bash
set -Eeuo pipefail
umask 022
cd "$(dirname "$0")"
base=/opt/dex-remote
user=dex-remote
[[ $EUID -eq 0 ]] || { echo "Run sudo bash install-native.sh"; exit 1; }
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 && "$(uname -m)" == x86_64 ]]
[[ -x server-bin/hbbs && -x server-bin/hbbr && -f access_manager.py ]]
if [[ -f "$base/server.env" ]]; then
  host=$(sed -n 's/^DEX_SERVER_HOST=//p' "$base/server.env")
else
  host="${1:-}"
  if [[ -z "$host" ]]; then read -r -p "VPS public IPv4 or DNS: " host; fi
fi
[[ "$host" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || { echo "Invalid host"; exit 1; }
apt-get update
apt-get install -y --no-install-recommends python3 libsodium23 libsqlite3-0 libssl3t64 libgcc-s1 libstdc++6 ca-certificates
for b in server-bin/hbbs server-bin/hbbr; do
  if ldd "$b" | grep -q 'not found'; then echo "Missing libraries: $b"; exit 1; fi
done
getent passwd "$user" >/dev/null || useradd --system --user-group --home-dir "$base/data" --shell /usr/sbin/nologin "$user"
install -d -m 755 "$base" "$base/bin"
install -d -m 700 -o "$user" -g "$user" "$base/data"
install -d -m 700 "$base/backups"
if [[ -f "$base/bin/hbbs" ]]; then
  backup=$(mktemp "$base/backups/pre-update-XXXXXXXX.tar.gz")
  units=$(mktemp -d "$base/backups/units-XXXXXXXX")
  cp -p /etc/systemd/system/dex-remote-{access,hbbs,hbbr}.service "$units/"
  verified=0
  rollback() {
    trap - EXIT
    if [[ $verified == 1 ]]; then
      cp -p "$units"/*.service /etc/systemd/system/
      systemctl daemon-reload
      bash native-ops.sh restore "$backup"
    else
      systemctl start dex-remote-access dex-remote-hbbs dex-remote-hbbr
    fi
    exit 1
  }
  trap rollback EXIT
  systemctl stop dex-remote-hbbs dex-remote-hbbr dex-remote-access
  tar -czf "$backup" -C "$base" bin data access_manager.py server.env
  sha256sum "$backup" > "$backup.sha256"
  bash native-ops.sh verify "$backup"
  verified=1
fi
install -m 755 server-bin/hbbs server-bin/hbbr "$base/bin/"
install -m 644 access_manager.py "$base/"
[[ -f "$base/server.env" ]] || printf 'DEX_SERVER_HOST=%s\n' "$host" > "$base/server.env"
chmod 600 "$base/server.env"
for service in access hbbs hbbr; do
  case "$service" in
    access) exec_line="/usr/bin/python3 $base/access_manager.py"; deps="";;
    hbbs) exec_line="$base/bin/hbbs -r $host:21117 -k _"; deps="After=dex-remote-access.service
Requires=dex-remote-access.service";;
    hbbr) exec_line="$base/bin/hbbr -k _"; deps="After=dex-remote-access.service
Requires=dex-remote-access.service";;
  esac
  cat > "/etc/systemd/system/dex-remote-$service.service" <<EOF
[Unit]
Description=DEX Remote $service
After=network.target
$deps
[Service]
User=$user
Group=$user
WorkingDirectory=$base/data
Environment=DEX_DB=$base/data/dex-access.sqlite3
Environment=DEX_ACCESS_API=http://127.0.0.1:21120
ExecStart=$exec_line
Restart=on-failure
RestartSec=3
Nice=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$base/data
[Install]
WantedBy=multi-user.target
EOF
done
systemctl daemon-reload
systemctl enable --now dex-remote-access
for i in {1..30}; do
  if python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:21120/v1/policy",timeout=1)' 2>/dev/null; then break; fi
  sleep 1
done
python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:21120/v1/policy",timeout=2)'
systemctl enable --now dex-remote-hbbs dex-remote-hbbr
bash native-ops.sh status
for i in {1..20}; do [[ -s "$base/data/id_ed25519.pub" ]] && break; sleep 1; done
test -s "$base/data/id_ed25519.pub"
trap - EXIT
cat "$base/data/id_ed25519.pub"
echo "Keep both key policies disabled. Do not expose TCP 8080 or 21120."

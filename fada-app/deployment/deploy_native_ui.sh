#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd /opt/fada
candidate="$1"
[[ "$candidate" =~ ^/opt/fada/native-staging\.[a-zA-Z0-9]+$ ]]
vhost=/etc/nginx/sites-available/fada.mkstudio.io.vn
backup=$(mktemp -d /opt/fada/rollback-native-ui.XXXXXXXX)
static=$(sudo -n mktemp -d /var/www/fada-native.XXXXXXXX)
sudo -n chmod 755 "$static"
sudo -n cp -a "$candidate/native-ui/." "$static/"
sudo -n chmod -R a+rX "$static"
test -s "$static/index.html"
sudo -n cat "$vhost" >"$backup/nginx.conf"
files=(native_api.py portal.py workspace.py task_pipeline.py personal_agents.py)
for file in "${files[@]}"; do cp -p "$file" "$backup/$file"; done
python3 - "$backup" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect('portal.sqlite3')) as current, closing(sqlite3.connect(Path(sys.argv[1])/'portal.sqlite3')) as snapshot:
    current.backup(snapshot)
    assert snapshot.execute('PRAGMA quick_check').fetchone()[0]=='ok'
PY
python3 "$candidate/native_nginx.py" "$backup/nginx.conf" "$backup/candidate.conf" "$static" prod

rollback() {
    local result=$?
    trap - ERR
    set +e
    sudo -n install -m 644 "$backup/nginx.conf" "$vhost"
    sudo -n nginx -t && sudo -n systemctl reload nginx
    for file in "${files[@]}"; do cp -p "$backup/$file" "$file"; done
    sudo -n systemctl restart fada-portal
    echo "Restored Fada release from $backup" >&2
    exit "$result"
}
trap rollback ERR
for file in "${files[@]}"; do
    install -m 640 "$candidate/$file" "$file.next"
    mv "$file.next" "$file"
done
sudo -n systemctl restart fada-portal
curl -fsS --retry 5 --retry-all-errors http://127.0.0.1:14620/health | grep -qx ok
sudo -n install -m 644 "$backup/candidate.conf" "$vhost"
sudo -n nginx -t
sudo -n systemctl reload nginx
base=https://fada.mkstudio.io.vn
curl -fsS "$base/health" | grep -qx ok
curl -fsS "$base/join" | grep -q 'Hệ thống nội bộ Fada'
test "$(curl -sS -o /dev/null -w '%{http_code}' "$base/work")" = 302
for route in agents skills channels; do
    test "$(curl -sS -o /dev/null -w '%{http_code}' "$base/$route")" = 302
done
test "$(curl -sS -o /dev/null -w '%{http_code}' "$base/v1/fada/session")" = 401
asset=$(grep -oE '/fada-ui/assets/index-[A-Za-z0-9_-]+\.js' "$static/index.html" | head -n 1)
curl -fsS -o /dev/null "$base$asset"
curl -fsS -o /dev/null https://app.mkstudio.io.vn/overview
systemctl is-active fada-telegram.timer
trap - ERR
echo "Fada is healthy. Rollback: $backup"

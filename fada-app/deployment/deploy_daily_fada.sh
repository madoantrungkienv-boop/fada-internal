#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
revision="$2"
[[ "$candidate" == /opt/fada/release-daily.* && "$revision" =~ ^[a-f0-9]{40}$ ]]
cd /opt/fada
exec 9>.daily-release.lock
flock -n 9

vhost=/etc/nginx/sites-available/fada.mkstudio.io.vn
base=https://fada.mkstudio.io.vn
other=https://app.mkstudio.io.vn/overview
backup=$(mktemp -d /opt/fada/rollback-daily.XXXXXXXX)
mkdir "$backup/runtime"
printf '%s\n' "$revision" > "$backup/new-revision"
curl -fsS --max-time 15 "$other" -o /dev/null
sudo -n cat "$vhost" > "$backup/nginx.conf"
cp -p .env ai-encryption.key bootstrap-roles.json "$backup/"
for setting in *-sealed.bin; do
    if [[ -f "$setting" ]]; then cp -p "$setting" "$backup/"; fi
done
sudo -n docker compose exec -T postgres pg_dump -U fada -d fada -Fc > "$backup/goclaw.dump"
sudo -n docker compose exec -T postgres pg_restore --list < "$backup/goclaw.dump" > "$backup/postgres-contents"
sudo -n docker compose exec -T goclaw tar -C /app -cf - data workspace > "$backup/goclaw-volumes.tar"
tar -tf "$backup/goclaw-volumes.tar" >/dev/null
mapfile -t files < <(find "$candidate" -maxdepth 1 -type f \( -name '*.py' -o -name '*.css' -o -name '*.js' -o -name logo.png \) -printf '%f\n' | sort)
for file in "${files[@]}"; do
    if [[ -f "$file" ]]; then cp -p "$file" "$backup/runtime/$file"; fi
done
printf '%s\n' "${files[@]}" > "$backup/runtime-files"
static=$(sudo -n mktemp -d /var/www/fada-native.XXXXXXXX)
sudo -n chmod 755 "$static"
sudo -n cp -a "$candidate/ui/." "$static/"
sudo -n chmod -R a+rX "$static"
test -s "$static/index.html"
python3 -B "$candidate/deployment/native_nginx.py" "$candidate/deployment/fada.nginx.conf" "$backup/next-nginx.conf" "$static" prod

python3 -B - "$backup" <<'PY'
from pathlib import Path
import re
import sys
p = Path(sys.argv[1])
config = p.joinpath('nginx.conf').read_text()
prefix = config.split('    location = /ai/openrouter/callback',1)[0]
assert len(prefix)<len(config) and 'listen 443 ssl;' in prefix
assert prefix.count('server_name fada.mkstudio.io.vn;')==2 and not re.search(r'location',prefix.split('listen 443 ssl;',1)[1])
p.joinpath('maintenance.conf').write_text(prefix+'    location / { return 503; }\n}\n')
PY

install_vhost() {
    sudo -n install -m 644 "$1" "$vhost"
    sudo -n nginx -t
    sudo -n systemctl reload nginx
}

portal_stopped=0
published=0
token_rotated=0
rollback() {
    local result=$?
    trap - ERR
    set +e
    sudo -n systemctl stop fada-telegram.timer fada-telegram.service
    if [[ "$portal_stopped" == 1 ]]; then
        sudo -n systemctl stop fada-portal
        if [[ "$published" == 0 && -f "$backup/portal.sqlite3" ]]; then
            python3 -B - "$backup/portal.sqlite3" <<'PY'
from contextlib import closing
import sqlite3
import sys
with closing(sqlite3.connect(sys.argv[1])) as snapshot, closing(sqlite3.connect('portal.sqlite3')) as target:
    snapshot.backup(target)
    assert target.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
PY
        fi
        for file in "${files[@]}"; do
            if [[ -f "$backup/runtime/$file" ]]; then cp -p "$backup/runtime/$file" "$file"; fi
        done
        if [[ "$token_rotated" == 1 ]]; then
            # If recreation failed, restore the original process settings as a unit.
            install -m 600 "$backup/.env" .env
            sudo -n docker compose up -d --no-deps --force-recreate goclaw
        fi
        sudo -n systemctl start fada-portal
    fi
    install_vhost "$backup/nginx.conf"
    sudo -n systemctl start fada-telegram.timer
    printf 'Fada release reverted. Backup: %s\n' "$backup" >&2
    exit "$result"
}
trap rollback ERR

install_vhost "$backup/maintenance.conf"
sudo -n systemctl stop fada-telegram.timer fada-telegram.service
sudo -n systemctl stop fada-portal
portal_stopped=1
python3 -B - "$backup/portal.sqlite3" <<'PY'
from contextlib import closing
import sqlite3
import sys
with closing(sqlite3.connect('file:portal.sqlite3?mode=ro',uri=True)) as source, closing(sqlite3.connect(sys.argv[1])) as snapshot:
    source.backup(snapshot)
    assert snapshot.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
PY
( cd "$backup" && sha256sum portal.sqlite3 goclaw.dump goclaw-volumes.tar > SHA256SUMS )
for file in "${files[@]}"; do
    install -m 640 "$candidate/$file" "$file.next"
    mv -f "$file.next" "$file"
done
python3 -B - <<'PY'
from pathlib import Path
import os
import re
import secrets
p=Path('.env')
value,count=re.subn(r'^FADA_GATEWAY_TOKEN=.*$','FADA_GATEWAY_TOKEN='+secrets.token_hex(32),p.read_text(),flags=re.M)
assert count==1
temp=p.with_suffix('.next')
temp.write_text(value)
os.chmod(temp,0o600)
temp.replace(p)
PY
token_rotated=1
sudo -n docker compose up -d --no-deps --force-recreate goclaw
curl -fsS --max-time 5 --retry 10 --retry-all-errors http://127.0.0.1:14621/health >/dev/null
sudo -n systemctl start fada-portal
curl -fsS --max-time 5 --retry 8 --retry-all-errors http://127.0.0.1:14620/health | grep -qx ok
install_vhost "$backup/next-nginx.conf"
published=1
# A successful reload signals Nginx before the replacement workers serve traffic.
curl -fsS --max-time 10 --retry 8 --retry-delay 2 --retry-all-errors "$base/health" | grep -qx ok
PYTHONPATH=/opt/fada python3 -B "$candidate/deployment/smoke_daily_production.py"
curl -fsS --max-time 15 "$other" -o /dev/null
sudo -n systemctl start fada-telegram.timer
systemctl is-active fada-portal.service fada-telegram.timer
printf '%s\n' "$revision" > "$backup/deployed"
trap - ERR
printf 'Deployed %s to %s. Backup: %s\n' "$revision" "$base" "$backup"

#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
revision=$2
[[ "$candidate" == /opt/fada/release-native-work.* && "$revision" =~ ^[a-f0-9]{40}$ ]]
test -x "$candidate/goclaw-native"
test -s "$candidate/ui/index.html"
cd /opt/fada
exec 9>.daily-release.lock
flock -n 9

vhost=/etc/nginx/sites-available/fada.mkstudio.io.vn
other=https://app.mkstudio.io.vn/overview
base=https://fada.mkstudio.io.vn
database=$(sed -n 's/^FADA_COMPANY_DB=//p' .env)
[[ "$database" =~ ^fada_company_[a-z0-9]+$ ]]
test -s work-db.dsn
feature=/etc/systemd/system/fada-portal.service.d/native-work.conf
test ! -e "$feature"
curl -fsS "$other" -o /dev/null
backup=$(mktemp -d /opt/fada/rollback-native-work.XXXXXXXX)
sudo -n cat "$vhost" > "$backup/nginx.conf"
cp -p .env "$backup/"
mkdir "$backup/runtime"
find "$candidate" -maxdepth 1 -name '*.py' -type f -printf '%f\n' | sort > "$backup/runtime-files"
while IFS= read -r file; do
    if [[ -f "$file" ]]; then cp -p "$file" "$backup/runtime/$file"; fi
done < "$backup/runtime-files"
static=$(sudo -n mktemp -d /var/www/fada-native.XXXXXXXX)
sudo -n chmod 755 "$static"
sudo -n cp -a "$candidate/ui/." "$static/"
sudo -n chmod -R a+rX "$static"
python3 -B - "$backup" "$static" <<'PY'
from pathlib import Path
import re
import sys
p=Path(sys.argv[1])
nginx=p.joinpath('nginx.conf').read_text()
prefix=nginx.split('    location = /ai/openrouter/callback',1)[0]
assert prefix.count('server_name fada.mkstudio.io.vn;')==2 and 'location' not in prefix.split('listen 443 ssl;',1)[1]
p.joinpath('maintenance.conf').write_text(prefix+'    location / { return 503; }\n}\n')
paths=set(re.findall(r'/var/www/fada-native\.[a-zA-Z0-9]+',nginx))
assert len(paths)==1
p.joinpath('next-nginx.conf').write_text(nginx.replace(paths.pop(),sys.argv[2]))
PY

install_vhost() {
    sudo -n install -m 644 "$1" "$vhost"
    sudo -n nginx -t
    sudo -n systemctl reload nginx
}

rollback() {
    local result=$?
    trap - ERR
    set +e
    install_vhost "$backup/maintenance.conf"
    sudo -n systemctl stop fada-telegram.timer fada-telegram.service fada-portal.service
    sudo -n rm -f -- "$feature"
    sudo -n systemctl daemon-reload
    cp -p "$backup/.env" .env
    while IFS= read -r file; do
        if [[ -f "$backup/runtime/$file" ]]; then cp -p "$backup/runtime/$file" "$file"; fi
    done < "$backup/runtime-files"
    sudo -n docker compose up -d --wait --no-deps goclaw
    sudo -n systemctl start fada-portal.service fada-telegram.timer
    install_vhost "$backup/nginx.conf"
    printf 'Previous Fada build restored with the live database intact. Backup: %s\n' "$backup" >&2
    exit "$result"
}
trap rollback ERR

install_vhost "$backup/maintenance.conf"
sudo -n systemctl stop fada-telegram.timer fada-telegram.service fada-portal.service
sudo -n docker compose exec -T goclaw tar -C /app -cf - data workspace > "$backup/goclaw-volumes.tar"
sudo -n docker compose stop goclaw
sudo -n docker compose exec -T postgres pg_dump -U fada -d "$database" -Fc > "$backup/goclaw.dump"
sudo -n docker compose exec -T postgres pg_restore --list < "$backup/goclaw.dump" > "$backup/postgres-contents"
sudo -n docker compose exec -T postgres psql -U fada -d "$database" -XqAt -v ON_ERROR_STOP=1 \
    -c 'SELECT (SELECT count(*) FROM fada_work.personal_agents)+(SELECT count(*) FROM fada_work.personal_skills);' \
    | grep -qx 0
(cd "$backup" && sha256sum goclaw.dump goclaw-volumes.tar .env nginx.conf > SHA256SUMS && sha256sum -c SHA256SUMS)

python3 -B - "$candidate/goclaw-native" <<'PY'
from pathlib import Path
import re
import sys
p=Path('.env')
env,count=re.subn(r'^FADA_COMPANY_BIN=.*$',lambda _: 'FADA_COMPANY_BIN='+sys.argv[1],p.read_text(),flags=re.M)
assert count==1
tmp=p.with_suffix('.next')
tmp.write_text(env)
tmp.replace(p)
PY
while IFS= read -r file; do
    install -m 640 "$candidate/$file" "$file.next"
    mv -f "$file.next" "$file"
done < "$backup/runtime-files"
printf '[Service]\nEnvironment=FADA_NATIVE_WORK=1\n' > "$backup/native-work.conf"
sudo -n install -m 644 "$backup/native-work.conf" "$feature"
sudo -n systemctl daemon-reload
sudo -n docker compose up -d --wait --no-deps goclaw
sudo -n systemctl start fada-portal.service
curl -fsS --retry 8 --retry-all-errors --retry-delay 1 http://127.0.0.1:14620/health | grep -qx ok
install_vhost "$backup/next-nginx.conf"
curl -fsS --retry 8 --retry-all-errors --retry-delay 1 "$base/health" | grep -qx ok
lib=$(sed -n 's/^Environment=PYTHONPATH=//p' /etc/systemd/system/fada-portal.service.d/work-database.conf)
[[ "$lib" =~ ^/opt/fada:/opt/fada/release-work\.[a-zA-Z0-9]+/python$ ]]
for role in member lead; do
    PYTHONPATH="$lib" FADA_NATIVE_WORK=1 FADA_WORK_DATABASE_FILE=/opt/fada/work-db.dsn FADA_SMOKE_ROLE="$role" \
        python3 -B "$candidate/deployment/smoke_daily_production.py"
done
curl -fsS "$other" -o /dev/null
sudo -n systemctl start fada-telegram.timer
printf '%s\n' "$revision" > "$backup/deployed"
printf 'Native GoClaw work active at %s. Backup: %s\n' "$base" "$backup"

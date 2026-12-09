#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
revision=$2
[[ "$candidate" == /opt/fada/release-work.* && "$revision" =~ ^[a-f0-9]{40}$ ]]
test -x "$candidate/goclaw-work"
test -f "$candidate/deployment/work_tasks.sql"
cd /opt/fada
exec 9>.daily-release.lock
flock -n 9

vhost=/etc/nginx/sites-available/fada.mkstudio.io.vn
base=https://fada.mkstudio.io.vn
other=https://app.mkstudio.io.vn/overview
original=$(sed -n 's/^FADA_COMPANY_DB=//p' .env)
[[ "$original" =~ ^fada_company_[a-z0-9]+$ ]]
test ! -e work-db.dsn
for unit in fada-portal fada-telegram; do
    test ! -e "/etc/systemd/system/$unit.service.d/work-database.conf"
done
curl -fsS "$other" -o /dev/null
python3 -m pip install --disable-pip-version-check --quiet --target "$candidate/python" 'psycopg[binary]==3.2.13'
export PYTHONPATH="/opt/fada:$candidate/python"
backup=$(mktemp -d /opt/fada/rollback-work.XXXXXXXX)
suffix=$(basename "$backup" | sed 's/^.*\.//' | tr '[:upper:]' '[:lower:]')
[[ "$suffix" =~ ^[a-z0-9]+$ ]]
database="fada_company_$suffix"
writer="fada_work_$suffix"
port=14622
sudo -n cat "$vhost" > "$backup/nginx.conf"
cp -p .env compose.override.yaml "$backup/"
mkdir "$backup/runtime"
find "$candidate" -maxdepth 1 -name '*.py' -type f -printf '%f\n' | sort > "$backup/runtime-files"
while IFS= read -r file; do
    if [[ -f "$file" ]]; then cp -p "$file" "$backup/runtime/$file"; fi
done < "$backup/runtime-files"
printf '%s\n' "$database" > "$backup/database"
printf '%s\n' "$revision" > "$backup/revision"
printf '%s\n' "$candidate" > "$backup/candidate"

python3 -B - "$backup" <<'PY'
from pathlib import Path
import sys
backup = Path(sys.argv[1])
nginx = (backup/'nginx.conf').read_text()
prefix = nginx.split('    location = /ai/openrouter/callback',1)[0]
assert prefix.count('server_name fada.mkstudio.io.vn;') == 2 and 'listen 443 ssl;' in prefix
assert 'location' not in prefix.split('listen 443 ssl;',1)[1]
(backup/'maintenance.conf').write_text(prefix+'    location / { return 503; }\n}\n')
PY

install_vhost() {
    sudo -n install -m 644 "$1" "$vhost"
    sudo -n nginx -t
    sudo -n systemctl reload nginx
}
dropins() {
    for unit in fada-portal fada-telegram; do
        local dir="/etc/systemd/system/$unit.service.d"
        sudo -n install -d -m 755 "$dir"
        if [[ "$1" == install ]]; then
            sudo -n install -m 644 "$backup/work-database.conf" "$dir/work-database.conf"
        else
            sudo -n rm -f -- "$dir/work-database.conf"
        fi
    done
    sudo -n systemctl daemon-reload
}

published=0
rollback() {
    local result=$?
    trap - ERR
    set +e
    if [[ "$published" == 1 ]]; then
        printf 'Public writes may exist. Preserve PostgreSQL and use the rollback export before changing the writer. Backup: %s\n' "$backup" >&2
        exit "$result"
    fi
    sudo -n systemctl stop fada-telegram.timer fada-telegram.service fada-portal.service
    dropins remove
    while IFS= read -r file; do
        if [[ -f "$backup/runtime/$file" ]]; then cp -p "$backup/runtime/$file" "$file"; fi
    done < "$backup/runtime-files"
    if [[ -f work-db.dsn ]]; then mv work-db.dsn "$backup/work-db.failed"; fi
    cp -p "$backup/.env" .env
    cp -p "$backup/compose.override.yaml" compose.override.yaml
    sudo -n docker compose up -d --wait postgres goclaw
    sudo -n systemctl start fada-portal.service fada-telegram.timer
    install_vhost "$backup/nginx.conf"
    printf 'Fada switched back to SQLite before opening public writes. Backup: %s\n' "$backup" >&2
    exit "$result"
}
trap rollback ERR

install_vhost "$backup/maintenance.conf"
sudo -n systemctl stop fada-telegram.timer fada-telegram.service fada-portal.service
sudo -n docker compose stop goclaw
python3 -B - "$backup/portal.sqlite3" <<'PY'
from contextlib import closing
import sqlite3
import sys
with closing(sqlite3.connect('file:portal.sqlite3?mode=ro',uri=True)) as source, \
        closing(sqlite3.connect(sys.argv[1])) as snapshot:
    source.backup(snapshot)
    assert snapshot.execute('PRAGMA integrity_check').fetchone() == ('ok',)
PY
sudo -n docker compose exec -T postgres pg_dump -U fada -d "$original" -Fc > "$backup/goclaw.dump"
(cd "$backup" && sha256sum portal.sqlite3 goclaw.dump .env compose.override.yaml nginx.conf > SHA256SUMS && sha256sum -c SHA256SUMS)
sudo -n docker compose exec -T postgres createdb -U fada "$database"
sudo -n docker compose exec -T postgres pg_restore -U fada -d "$database" --exit-on-error --no-owner < "$backup/goclaw.dump"

python3 -B - "$database" "$candidate" "$port" <<'PY'
from pathlib import Path
import sys
db, candidate, port = sys.argv[1:]
env = Path('.env')
current = env.read_text().splitlines()
next_env = [line for line in current if not line.startswith(('FADA_COMPANY_DB=','FADA_COMPANY_BIN='))]
next_env.extend(('FADA_COMPANY_DB='+db, 'FADA_COMPANY_BIN='+candidate+'/goclaw-work'))
next_path = env.with_suffix('.next')
next_path.write_text('\n'.join(next_env)+'\n')
next_path.replace(env)
file = Path('compose.override.yaml')
compose = file.read_text()
assert compose.count('services:\n') == 1 and '\n  postgres:' not in compose
file.write_text(compose.replace('services:\n', f'services:\n  postgres:\n    ports:\n      - "127.0.0.1:{port}:5432"\n', 1))
PY
sudo -n docker compose up -d --wait --no-deps postgres
python3 -B - "$backup" "$database" "$writer" "$port" <<'PY' | sudo -n docker compose exec -T postgres psql -Xq -v ON_ERROR_STOP=1 -U fada -d "$database"
from pathlib import Path
import secrets
import sys
from urllib.parse import quote
backup, database, role, port = sys.argv[1:]
pw = secrets.token_hex(24)
env = dict(line.split('=',1) for line in Path('.env').read_text().splitlines() if '=' in line and not line.startswith('#'))
Path(backup,'admin.dsn').write_text(f'postgresql://fada:{quote(env["FADA_DB_PASSWORD"],safe="")}@127.0.0.1:{port}/{database}')
Path('work-db.dsn').write_text(f'postgresql://{role}:{pw}@127.0.0.1:{port}/{database}')
print(f"CREATE ROLE {role} LOGIN PASSWORD '{pw}';")
PY
python3 -B "$candidate/deployment/migrate_work_database.py" load --sqlite "$backup/portal.sqlite3" \
    --dsn-file "$backup/admin.dsn" --tenant "$(<company-tenant-id)" --writer "$writer"
python3 -B "$candidate/deployment/migrate_work_database.py" unload --sqlite "$backup/portal.sqlite3" \
    --dsn-file "$backup/admin.dsn" --output "$backup/rehearsal.sqlite3"

while IFS= read -r file; do
    install -m 640 "$candidate/$file" "$file.next"
    mv -f "$file.next" "$file"
done < "$backup/runtime-files"
printf '[Service]\nEnvironment=PYTHONPATH=/opt/fada:%s/python\nEnvironment=FADA_WORK_DATABASE_FILE=/opt/fada/work-db.dsn\n' \
    "$candidate" > "$backup/work-database.conf"
dropins install
sudo -n docker compose up -d --wait --no-deps goclaw
curl -fsS --retry 8 --retry-all-errors http://127.0.0.1:14621/health >/dev/null
sudo -n systemctl start fada-portal.service
curl -fsS --retry 8 --retry-all-errors http://127.0.0.1:14620/health | grep -qx ok
FADA_WORK_DATABASE_FILE=/opt/fada/work-db.dsn python3 -B - <<'PY'
from contextlib import closing
from portal import db
with closing(db()) as connection:
    assert connection.execute('SELECT count(*) FROM jobs').fetchone()[0] >= 0
PY
published=1
install_vhost "$backup/nginx.conf"
curl -fsS --retry 8 --retry-all-errors --retry-delay 1 "$base/health" | grep -qx ok
for role in member lead; do
    FADA_SMOKE_ROLE="$role" FADA_WORK_DATABASE_FILE=/opt/fada/work-db.dsn \
        python3 -B "$candidate/deployment/smoke_daily_production.py"
done
curl -fsS "$other" -o /dev/null
sudo -n systemctl start fada-telegram.timer
printf '%s\n' "$revision" > "$backup/deployed"
printf 'Fada work writer active at %s. Rollback snapshot: %s\n' "$base" "$backup"

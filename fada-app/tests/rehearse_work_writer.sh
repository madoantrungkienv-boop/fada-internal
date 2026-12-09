#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
[[ "$candidate" == /opt/fada/native-staging.*/work-writer.* && -f "$candidate/portal.py" ]]
cd /opt/fada
source_db=$(sed -n 's/^FADA_COMPANY_DB=//p' .env)
[[ "$source_db" =~ ^fada_company_[a-z0-9]+$ ]]
tenant=$(<company-tenant-id)
container="fada-work-writer-$(basename "$candidate" | sed 's/^.*\.//' | tr '[:upper:]' '[:lower:]')"
base_image=$(sudo -n docker inspect --format '{{.Config.Image}}' "$(sudo -n docker compose ps -q postgres)")
sudo -n docker compose exec -T postgres pg_dump -U fada -d "$source_db" -Fc > "$candidate/gateway.dump"
python3 -B - "$candidate" <<'PY'
from contextlib import closing
from pathlib import Path
import secrets
import sqlite3
import sys
root = Path(sys.argv[1])
(root/'postgres.env').write_text('POSTGRES_PASSWORD='+secrets.token_hex(24)+'\n')
with closing(sqlite3.connect('file:portal.sqlite3?mode=ro',uri=True)) as source, \
        closing(sqlite3.connect(root/'production-copy.sqlite3')) as target:
    source.backup(target)
PY
sudo -n docker run -d --name "$container" -p 127.0.0.1::5432 --env-file "$candidate/postgres.env" "$base_image" >/dev/null
printf '%s\n' "$container" > "$candidate/container"
for attempt in {1..35}; do
    if sudo -n docker exec "$container" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; then break; fi
    sleep 1
done
port=$(sudo -n docker port "$container" 5432/tcp | cut -d: -f2)
for name in work_copy work_fixture; do
    sudo -n docker exec "$container" createdb -U postgres "$name"
    sudo -n docker exec -i "$container" pg_restore --exit-on-error --no-owner -U postgres -d "$name" < "$candidate/gateway.dump"
done
python3 -B - "$candidate" "$port" <<'PY' | sudo -n docker exec -i "$container" psql -Xq -v ON_ERROR_STOP=1 -U postgres
from pathlib import Path
import secrets
import sys
root, port = Path(sys.argv[1]), sys.argv[2]
admin = (root/'postgres.env').read_text().strip().split('=',1)[1]
password = secrets.token_hex(24)
for database in ('work_copy','work_fixture'):
    (root/(database+'.admin')).write_text(f'postgresql://postgres:{admin}@127.0.0.1:{port}/{database}')
(root/'writer.dsn').write_text(f'postgresql://fada_work_stage:{password}@127.0.0.1:{port}/work_fixture')
print(f"CREATE ROLE fada_work_stage LOGIN PASSWORD '{password}';")
PY

cd "$candidate"
export PYTHONPATH="$candidate/python"
python3 -m pip install --disable-pip-version-check --quiet --target "$PYTHONPATH" 'psycopg[binary]==3.2.13'
mkdir fixture restored
FADA_ROOT="$candidate/fixture" python3 -B tests/check_team_tasks_trial.py seed
for entry in work_copy:production-copy.sqlite3 work_fixture:fixture/portal.sqlite3; do
    db=${entry%:*}
    snapshot=${entry#*:}
    python3 -B deployment/migrate_work_database.py load --sqlite "$snapshot" --dsn-file "$db.admin" \
        --writer fada_work_stage --tenant "$tenant"
done

FADA_ROOT="$candidate/fixture" FADA_WORK_DATABASE_FILE="$candidate/writer.dsn" \
    python3 -B tests/check_team_tasks_trial.py verify "$candidate/fixture"
FADA_ROOT="$candidate/fixture" FADA_WORK_DATABASE_FILE="$candidate/writer.dsn" \
    python3 -B tests/check_work_writer_services.py work_fixture.admin
python3 -B deployment/migrate_work_database.py unload --sqlite fixture/portal.sqlite3 \
    --dsn-file work_fixture.admin --output restored/portal.sqlite3
cp fixture/bootstrap-roles.json restored/
FADA_ROOT="$candidate/restored" python3 -B tests/check_team_tasks_trial.py verify-rollback "$candidate/fixture"

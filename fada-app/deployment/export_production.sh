#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export LC_ALL=C.UTF-8
cd /opt/fada
export_root="$1"
[[ "$export_root" =~ ^/opt/fada/export-fada\.[a-zA-Z0-9]+$ && -d "$export_root" ]]
IFS= read -r password
password=${password%$'\r'}
[[ "$password" =~ ^[0-9a-f]{64}$ ]]
trap 'unset password' EXIT
data="$export_root/snapshot"
mkdir -p "$data"/{postgres,sqlite,files,opt-fada,systemd,etc-fada}
database=$(sed -n 's/^FADA_COMPANY_DB=//p' .env)
database=${database:-fada}
[[ "$database" =~ ^fada(_company_[a-z0-9]+)?$ ]]

goclaw_id=$(sudo -n docker compose ps -q goclaw)
postgres_id=$(sudo -n docker compose ps -q postgres)
goclaw_image=$(sudo -n docker inspect --format '{{.Image}}' "$goclaw_id")
postgres_image=$(sudo -n docker inspect --format '{{.Image}}' "$postgres_id")
ui_root=$(sudo -n awk '/alias \/var\/www\/fada-native\./ {print $2; exit}' /etc/nginx/sites-available/fada.mkstudio.io.vn)
ui_root=${ui_root%/;}
[[ "$ui_root" =~ ^/var/www/fada-native\.[a-zA-Z0-9]+$ ]]

{
    date -u '+snapshot_started_utc=%Y-%m-%dT%H:%M:%SZ'
    printf 'goclaw_image_id=%s\npostgres_image_id=%s\nui_root=%s\n' "$goclaw_image" "$postgres_image" "$ui_root"
    printf 'goclaw_image_ref='
    sudo -n docker inspect --format '{{.Config.Image}}' "$goclaw_id"
    printf 'postgres_image_ref='
    sudo -n docker inspect --format '{{.Config.Image}}' "$postgres_id"
    sudo -n docker compose exec -T goclaw /app/goclaw version
} > "$export_root/runtime-versions.txt"

python3 - "$data/sqlite/portal.sqlite3" <<'PY'
import sqlite3
import sys
from contextlib import closing

with closing(sqlite3.connect('file:portal.sqlite3?mode=ro', uri=True)) as source:
    with closing(sqlite3.connect(sys.argv[1])) as backup:
        source.backup(backup)
        assert backup.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        for table in ('people','projects','jobs','attachments','personal_agents','personal_skills',
                      'ai_connections','personal_publication_channels','project_ai_grants','job_history','facebook_receipts'):
            count = backup.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            print(f'{table}: {count}')
PY
sudo -n docker compose exec -T postgres pg_dump -U fada -d "$database" --format=custom > "$data/postgres/goclaw.dump"
sudo -n docker compose exec -T postgres pg_dumpall -U fada --globals-only > "$data/postgres/globals.sql"
sudo -n docker compose exec -T postgres pg_restore --list < "$data/postgres/goclaw.dump" > "$data/postgres/contents.txt"
test -s "$data/postgres/contents.txt"

sudo -n docker compose exec -T goclaw tar -C /app -cf - data workspace > "$data/files/goclaw-volumes.tar"
tar -tf "$data/files/goclaw-volumes.tar" >/dev/null

for path in .env ai-encryption.key bootstrap-roles.json company-tenant-id compose.override.yaml; do
    if [[ -f "$path" ]]; then cp -p -- "$path" "$data/opt-fada/"; fi
done
runtime=$(sed -n 's/^FADA_COMPANY_BIN=//p' .env)
if [[ -n "$runtime" ]]; then
    runtime=$(realpath "$runtime")
    [[ "$runtime" =~ ^/opt/fada/release-daily\.[A-Za-z0-9]+/goclaw-company$ ]]
    cp -p -- "$runtime" "${runtime%/*}"/000101_fada_personal_providers.{up,down}.sql "$data/files/"
fi
for path in *-sealed.bin *-settings.json *.enc; do
    if [[ -f "$path" ]]; then cp -p -- "$path" "$data/opt-fada/"; fi
done
for unit in fada-portal.service fada-telegram.service fada-telegram.timer; do
    systemctl cat --no-pager "$unit" > "$data/systemd/$unit"
done
if sudo -n test -f /etc/fada/resend.env; then
    sudo -n cat /etc/fada/resend.env > "$data/etc-fada/resend.env"
fi
sudo -n cat /etc/nginx/sites-available/fada.mkstudio.io.vn > "$export_root/fada.nginx.conf"
cp "$export_root/runtime-versions.txt" "$data/"
date -u '+snapshot_finished_utc=%Y-%m-%dT%H:%M:%SZ' >> "$export_root/runtime-versions.txt"
find . -maxdepth 1 -type f \( -name '*.py' -o -name '*.js' -o -name '*.css' -o -name 'logo.png' -o -name 'compose.yaml' \) \
    ! -name '*.before-*' -print0 | tar -czf "$export_root/fada-live-source.tar.gz" --null -T -
tar -czf "$export_root/fada-live-ui.tar.gz" -C "$ui_root" .

# The exact runtime is useful even if the installed image did not retain source revision metadata.
sudo -n docker save "$goclaw_image" "$postgres_image" | gzip -1 > "$data/docker-images.tar.gz"
gzip -t "$data/docker-images.tar.gz"
(
    cd "$data"
    find . -type f -print0 | sort -z | xargs -0 sha256sum
) > "$export_root/snapshot-sha256.txt"
cp "$export_root/snapshot-sha256.txt" "$data/SHA256SUMS"
tar -C "$data" -cf - . | gpg --homedir "$export_root" --batch --yes --pinentry-mode loopback \
    --passphrase-fd 3 --symmetric --cipher-algo AES256 --compress-algo none \
    --output "$export_root/fada-production.tar.gpg" 3<<<"$password"
gpg --homedir "$export_root" --batch --pinentry-mode loopback --passphrase-fd 3 \
    --decrypt "$export_root/fada-production.tar.gpg" 3<<<"$password" \
    | tar -tf - > "$export_root/snapshot-contents.txt"
cd "$export_root"
sha256sum fada-production.tar.gpg fada-live-source.tar.gz fada-live-ui.tar.gz > transport-sha256.txt
chmod 600 ./*.gpg ./*.gz ./*.txt ./*.conf
echo "Export verified"

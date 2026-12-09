#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
backup=$(realpath "$1")
[[ "$backup" == /opt/fada/rollback-work.* && -f "$backup/deployed" ]]
candidate=$(<"$backup/candidate")
[[ "$candidate" == /opt/fada/release-work.* && -d "$candidate/python" ]]
cd /opt/fada
exec 9>.daily-release.lock
flock -n 9
test -s work-db.dsn
test "$(sed -n 's/^FADA_COMPANY_DB=//p' .env)" = "$(<"$backup/database")"
(cd "$backup" && sha256sum -c SHA256SUMS)
export PYTHONPATH="/opt/fada:$candidate/python"
vhost=/etc/nginx/sites-available/fada.mkstudio.io.vn
drill=$(mktemp -d "$backup/reverse.XXXXXXXX")

install_vhost() {
    sudo -n install -m 644 "$1" "$vhost"
    sudo -n nginx -t
    sudo -n systemctl reload nginx
}

opened=0
restore_postgres() {
    local result=$?
    trap - ERR
    if [[ "$opened" == 1 ]]; then
        printf 'SQLite may have received new writes. Keep this database for reconciliation.\n' >&2
        exit "$result"
    fi
    set +e
    sudo -n systemctl stop fada-portal.service
    for unit in fada-portal fada-telegram; do
        sudo -n install -m 644 "$backup/work-database.conf" "/etc/systemd/system/$unit.service.d/work-database.conf"
    done
    sudo -n systemctl daemon-reload
    sudo -n systemctl start fada-portal.service fada-telegram.timer
    install_vhost "$backup/nginx.conf"
    exit "$result"
}
trap restore_postgres ERR

install_vhost "$backup/maintenance.conf"
sudo -n systemctl stop fada-telegram.timer fada-telegram.service fada-portal.service
python3 -B "$candidate/deployment/migrate_work_database.py" unload --sqlite "$backup/portal.sqlite3" \
    --dsn-file "$backup/admin.dsn" --output "$drill/portal.sqlite3"
cp -p /opt/fada/portal.sqlite3 "$drill/pre-rollback.sqlite3"
install -m 600 "$drill/portal.sqlite3" /opt/fada/portal.sqlite3.next
mv -f /opt/fada/portal.sqlite3.next /opt/fada/portal.sqlite3
for unit in fada-portal fada-telegram; do
    sudo -n rm -f -- "/etc/systemd/system/$unit.service.d/work-database.conf"
done
sudo -n systemctl daemon-reload
sudo -n systemctl start fada-portal.service
curl -fsS --retry 8 --retry-all-errors http://127.0.0.1:14620/health | grep -qx ok
opened=1
install_vhost "$backup/nginx.conf"
sudo -n systemctl start fada-telegram.timer
mv work-db.dsn "$drill/previous.dsn"
printf 'Fada restored to SQLite with PostgreSQL changes as of rollback. Preserved files: %s\n' "$drill"

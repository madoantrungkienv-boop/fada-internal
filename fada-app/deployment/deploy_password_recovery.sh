#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd /opt/fada
candidate="$1"
[[ "$candidate" =~ ^/opt/fada/native-staging\.[a-zA-Z0-9]+$ ]]
backup=$(mktemp -d /opt/fada/rollback-password-recovery.XXXXXXXX)
files=(portal.py workspace.py login_mail.py)
for file in "${files[@]}"; do cp -p "$file" "$backup/$file"; done

rollback() {
    local result=$?
    trap - ERR
    set +e
    for file in "${files[@]}"; do cp -p "$backup/$file" "$file"; done
    sudo -n systemctl restart fada-portal
    echo "Restored Fada sources from $backup" >&2
    exit "$result"
}
trap rollback ERR
for file in "${files[@]}"; do
    install -m 640 "$candidate/$file" "$file.next"
    mv "$file.next" "$file"
done
sudo -n systemctl restart fada-portal
base=https://fada.mkstudio.io.vn
curl -fsS --retry 6 --retry-all-errors "$base/health" | grep -qx ok
curl -fsS "$base/join" | grep -q '/join/forgot-password'
curl -fsS "$base/join/forgot-password" | grep -q 'name="email"'
curl -fsS "$base/join/reset-password" | grep -q 'name="confirm"'
test "$(curl -sS -o /dev/null -w '%{http_code}' "$base/v1/fada/session")" = 401
trap - ERR
echo "Fada password recovery routes are healthy. Rollback: $backup"

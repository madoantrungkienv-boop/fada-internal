#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage=$(realpath "$1")
candidate=$(realpath "$2")
[[ "$stage" == /opt/fada/native-staging.* && "$candidate" == "$stage"/pr1.* ]]
cd "$stage"
sudo -n docker compose up -d --no-build --wait
image=$(sudo -n docker inspect --format '{{.Image}}' "$(sudo -n docker compose ps -q goclaw)")
test "$image" = 'sha256:a28e154ed78ace6f14a028b48be91233eea2c44df4b60fadddda7d72049030e5'
sudo -n docker compose exec -T goclaw /app/goclaw version | grep -F ed8578e504f5eeef098bc78423505b003d1ab634
cd "$candidate"
mkdir -m 700 fixture
grep '^FADA_GATEWAY_TOKEN=' "$stage/.env" > fixture/.env
test -s fixture/.env
export FADA_ROOT="$candidate/fixture" FADA_PORT=14633 FADA_GOCLAW_PORT=14631
export FADA_ORIGIN=http://localhost:14632 FADA_GOCLAW_URL=http://127.0.0.1:14631
python3 -B tests/check_access.py --seed
python3 -B deployment/native_nginx.py deployment/fada.nginx.conf nginx.conf "$candidate/ui" stage
nohup python3 -B portal.py >portal.log 2>&1 </dev/null &
echo $! > portal.pid
nginx -p "$candidate" -c "$candidate/nginx.conf" -t
nginx -p "$candidate" -c "$candidate/nginx.conf"
curl --retry 8 --retry-all-errors --retry-delay 1 -fsS http://127.0.0.1:14632/health
echo

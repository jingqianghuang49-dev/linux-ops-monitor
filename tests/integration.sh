#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose config -q
project="ops-ci-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
OPS_TEST_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
export OPS_TEST_PASSWORD

stack() {
    docker compose -p "$project" -f docker-compose.yml -f tests/compose.test.yml "$@"
}

stack config -q
trap 'stack down --volumes --timeout 5' EXIT
stack up -d --wait --wait-timeout 120
stack exec -T nginx nginx -t
stack exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
stack exec -T prometheus promtool check rules /etc/prometheus/rules/alerts.yml
stack exec -T alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
stack exec -T prometheus promtool test rules /etc/prometheus/alerts.test.yml

python3 tests/check_stack.py "$(stack port nginx 80)" \
    "$(stack port prometheus 9090)" "$(stack port grafana 3000)"

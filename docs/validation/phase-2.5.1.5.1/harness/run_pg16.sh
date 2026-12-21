#!/usr/bin/env bash
# Cluster PostgreSQL 16 jetable (socket Unix seule), détruit en sortie. À lancer en root.
# Usage : run_pg16.sh <dossier backend> <dossier des substituts>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; B=/usr/lib/postgresql/16/bin
D="$(mktemp -d /var/tmp/rtocpg.XXXXXX)"; chown postgres:postgres "$D"
trap 'runuser -u postgres -- $B/pg_ctl -D "$D/data" -w stop >/dev/null 2>&1 || true; rm -rf "$D"' EXIT
runuser -u postgres -- $B/initdb -D "$D/data" -A trust >/dev/null
runuser -u postgres -- $B/pg_ctl -D "$D/data" -o "-k $D -c listen_addresses=''" -l "$D/log" -w start >/dev/null
runuser -u postgres -- $B/createdb -h "$D" rtoc_test
cp "$here/pg16_indexer_check.py" "$D/check.py"
cd "$1"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$2:$PWD" PG_DSN="host=$D dbname=rtoc_test user=postgres" \
  DATABASE_URL=postgresql://test:test@localhost:5432/test API_TOKEN=test-token \
  API_TOKEN_SOURCE=test-token-source-123456789012345678901234 python3 "$D/check.py"

#!/usr/bin/env bash
# Launch a disposable PostgreSQL 16 + pgvector container for integration tests.
# The trap removes only the container created by this invocation (by its ID).
set -Eeuo pipefail

command -v docker >/dev/null || { echo "NOT VERIFIED: docker CLI is required" >&2; exit 2; }
command -v python >/dev/null || { echo "python is required" >&2; exit 2; }

image="pgvector/pgvector:pg16"
# Offline by design: the image must already be loaded (docker load).
docker image inspect "$image" >/dev/null 2>&1 || {
  echo "NOT VERIFIED: image $image absent (docker load it before running)" >&2
  exit 2
}

container_name="prof-ai-pg-test-$$-${RANDOM}"
password="$(python -c 'import secrets; print(secrets.token_urlsafe(24))')"
container_id=""
cleanup() {
  if [[ -n "$container_id" ]]; then
    docker rm -f -v "$container_id" >/dev/null 2>&1 || echo "Cleanup failed: $container_id" >&2
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

container_id="$(docker run -d --pull=never \
  --name "$container_name" \
  --label "prof-ai.test-campaign=$container_name" \
  -e POSTGRES_PASSWORD="$password" \
  -p 127.0.0.1::5432 \
  "$image")"

host_port="$(docker port "$container_id" 5432/tcp | head -n1 | sed -E 's/.*:([0-9]+)$/\1/')"
[[ "$host_port" =~ ^[0-9]+$ ]] || { echo "Could not determine published port" >&2; exit 1; }

# -h forces TCP: the temporary init server only listens on the Unix socket.
ready=0
for _ in $(seq 1 60); do
  if docker exec "$container_id" pg_isready -h 127.0.0.1 -p 5432 -U postgres >/dev/null 2>&1 &&
    python -c "import socket; socket.create_connection(('127.0.0.1', $host_port), 2).close()" 2>/dev/null; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != "1" ]]; then
  docker logs "$container_id" >&2 || true
  echo "Disposable PostgreSQL not ready on 127.0.0.1:$host_port" >&2
  exit 1
fi

query() { docker exec "$container_id" psql -h 127.0.0.1 -U postgres -d postgres -Atqc "$1"; }
version_num="$(query "SHOW server_version_num")"
[[ "$version_num" == 16* ]] || { echo "PostgreSQL 16 required, got $version_num" >&2; exit 1; }
[[ "$(query "SELECT count(*) FROM pg_available_extensions WHERE name = 'vector'")" == "1" ]] || {
  echo "pgvector unavailable in $image" >&2
  exit 1
}
system_identifier="$(query "SELECT system_identifier FROM pg_control_system()")"
[[ "$system_identifier" =~ ^[0-9]+$ ]] || { echo "Cannot read system identifier" >&2; exit 1; }
docker exec "$container_id" createdb -h 127.0.0.1 -U postgres prof_ai_test_admin

export TEST_DATABASE_URL="postgresql://postgres:${password}@127.0.0.1:${host_port}/prof_ai_test_admin"
export TEST_DATABASE_ALLOW_MUTATION=1
export TEST_DATABASE_DISPOSABLE=1
export TEST_DATABASE_SYSTEM_IDENTIFIER="$system_identifier"
export TEST_DATABASE_SERVER_PORT=5432

cd "$(dirname "$0")/.."
python -m pytest tests/test_integration.py -m integration -q "$@"

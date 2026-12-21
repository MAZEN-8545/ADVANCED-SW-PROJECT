#!/usr/bin/env bash
# Dedicated, disposable load-test stack for PayLink.
#
# This never touches the normal `docker compose` development stack or its database.
# All containers/networks created here use the `paylink-lt-` prefix (override with
# PAYLINK_LT_PREFIX) and dedicated host ports (18000, 55433, 19001-19003). The
# database has no named volume; its data disappears with the container. `stop`
# removes only resources created by this prefix.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${PAYLINK_LT_PREFIX:-paylink-lt}"
NETWORK="${PREFIX}-net"
DB="${PREFIX}-db"
ELECTROCO="${PREFIX}-electroco"
AQUACO="${PREFIX}-aquaco"
TOPUPNET="${PREFIX}-topupnet"
APP="${PREFIX}-app"
APP_IMAGE="${PREFIX}-app:local"
MOCK_IMAGE="${PREFIX}-mock:local"

APP_PORT="${PAYLINK_LT_APP_PORT:-18000}"
DB_PORT="${PAYLINK_LT_DB_PORT:-55433}"
ELECTROCO_PORT="${PAYLINK_LT_ELECTROCO_PORT:-19001}"
AQUACO_PORT="${PAYLINK_LT_AQUACO_PORT:-19002}"
TOPUPNET_PORT="${PAYLINK_LT_TOPUPNET_PORT:-19003}"

DB_USER="paylink_lt"
DB_PASSWORD="paylink_lt_pw"
DB_NAME="paylink_lt"

# Disposable, load-test-only signing secret. It is not used by the dev or production stack.
AUTH_SECRET="${PAYLINK_LT_AUTH_SECRET:-loadtest-only-auth-secret-0123456789abcdef}"

CONTAINERS=("$APP" "$TOPUPNET" "$AQUACO" "$ELECTROCO" "$DB")

exists() {
  docker ps -a --format '{{.Names}}' | grep -qx "$1"
}

wait_http() {
  local url="$1" label="$2"
  for _ in $(seq 1 60); do
    if curl -sS -o /dev/null "$url" 2>/dev/null; then
      return 0
    fi
    sleep 0.5
  done
  echo "Timed out waiting for $label at $url" >&2
  return 1
}

start() {
  for name in "${CONTAINERS[@]}"; do
    if exists "$name"; then
      echo "Container $name already exists. Run '$0 stop' first (removes disposable load-test resources only)." >&2
      exit 1
    fi
  done

  echo "Building dedicated load-test images (cached layers reused)..."
  docker build -t "$APP_IMAGE" -f "$ROOT/Dockerfile" "$ROOT" >/dev/null
  docker build -t "$MOCK_IMAGE" -f "$ROOT/mock_billers/Dockerfile" "$ROOT" >/dev/null

  docker network inspect "$NETWORK" >/dev/null 2>&1 || docker network create "$NETWORK" >/dev/null

  echo "Starting disposable PostgreSQL ($DB on 127.0.0.1:$DB_PORT)..."
  docker run -d --name "$DB" --network "$NETWORK" --network-alias db \
    -e POSTGRES_USER="$DB_USER" -e POSTGRES_PASSWORD="$DB_PASSWORD" -e POSTGRES_DB="$DB_NAME" \
    -p "127.0.0.1:${DB_PORT}:5432" postgres:16-bookworm >/dev/null

  for _ in $(seq 1 60); do
    if docker exec "$DB" pg_isready -U "$DB_USER" -d "$DB_NAME" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
  docker exec "$DB" pg_isready -U "$DB_USER" -d "$DB_NAME" >/dev/null

  echo "Starting disposable mock billers (9001/9002/9003 -> 127.0.0.1:${ELECTROCO_PORT}/${AQUACO_PORT}/${TOPUPNET_PORT})..."
  docker run -d --name "$ELECTROCO" --network "$NETWORK" --network-alias electroco \
    -p "127.0.0.1:${ELECTROCO_PORT}:9001" "$MOCK_IMAGE" \
    uvicorn mock_billers.electroco.main:app --host 0.0.0.0 --port 9001 --workers 1 >/dev/null
  docker run -d --name "$AQUACO" --network "$NETWORK" --network-alias aquaco \
    -p "127.0.0.1:${AQUACO_PORT}:9002" "$MOCK_IMAGE" \
    uvicorn mock_billers.aquaco.main:app --host 0.0.0.0 --port 9002 --workers 1 >/dev/null
  docker run -d --name "$TOPUPNET" --network "$NETWORK" --network-alias topupnet \
    -p "127.0.0.1:${TOPUPNET_PORT}:9003" "$MOCK_IMAGE" \
    uvicorn mock_billers.topupnet.main:app --host 0.0.0.0 --port 9003 --workers 1 >/dev/null

  wait_http "http://127.0.0.1:${ELECTROCO_PORT}/docs" "ElectroCo mock"
  wait_http "http://127.0.0.1:${AQUACO_PORT}/docs" "AquaCo mock"
  wait_http "http://127.0.0.1:${TOPUPNET_PORT}/docs" "TopUpNet mock"

  echo "Starting disposable PayLink API (127.0.0.1:$APP_PORT)..."
  docker run -d --name "$APP" --network "$NETWORK" --network-alias paylink \
    -e "DATABASE_URL=postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@db:5432/${DB_NAME}" \
    -e "AUTH_TOKEN_SECRET=${AUTH_SECRET}" \
    -e "AUTH_TOKEN_TTL_SECONDS=7200" \
    -p "127.0.0.1:${APP_PORT}:8000" "$APP_IMAGE" >/dev/null

  # Entrypoint applies migrations, seeds the demo catalog, then starts uvicorn.
  wait_http "http://127.0.0.1:${APP_PORT}/health" "PayLink API"
  echo "PayLink load-test stack is ready."
}

stop() {
  for name in "${CONTAINERS[@]}"; do
    if exists "$name"; then
      echo "Removing disposable container $name..."
      docker rm -f -v "$name" >/dev/null
    fi
  done
  if docker network inspect "$NETWORK" >/dev/null 2>&1; then
    echo "Removing disposable network $NETWORK..."
    docker network rm "$NETWORK" >/dev/null
  fi
  echo "Disposable load-test stack removed."
}

status() {
  docker ps -a --filter "name=${NETWORK%%-net}-" --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
}

logs() {
  docker logs "${1:-$APP}"
}

psql_cmd() {
  docker exec "$DB" psql -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 "$@"
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  logs) shift; logs "$@" ;;
  psql) shift; psql_cmd "$@" ;;
  *)
    echo "Usage: $0 {start|stop|status|logs [container]|psql [psql args...]}" >&2
    exit 2
    ;;
esac

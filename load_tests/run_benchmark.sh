#!/usr/bin/env bash
# Run the PayLink NFR-2 payment benchmark against an already-started disposable stack.
#
# Prerequisites:
#   bash load_tests/stack.sh start
#   .venv312 has locust==2.48.0 and httpx installed (load_tests/requirements.txt)
#
# This script does not reset mocks or databases. Run it once per fresh stack, or
# restart the disposable stack (bash load_tests/stack.sh stop && bash load_tests/stack.sh start)
# before another run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv312/bin/python"
LOCUST="$ROOT/.venv312/bin/locust"

BASE_URL="${PAYLINK_LT_BASE_URL:-http://127.0.0.1:18000}"
ELECTROCO_URL="${PAYLINK_LT_ELECTROCO_URL:-http://127.0.0.1:19001}"
PREFIX="${PAYLINK_LT_PREFIX:-paylink-lt}"
DB_CONTAINER="${PREFIX}-db"
APP_CONTAINER="${PREFIX}-app"
ELECTROCO_CONTAINER="${PREFIX}-electroco"
AQUACO_CONTAINER="${PREFIX}-aquaco"
TOPUPNET_CONTAINER="${PREFIX}-topupnet"
MANIFEST="${LT_MANIFEST:-$ROOT/load_tests/data/manifest.json}"
RESULTS_ROOT="${LT_RESULTS_ROOT:-$ROOT/load_tests/results}"
REPORTS_DIR="${LT_REPORTS_DIR:-$ROOT/load_tests/reports}"
RATE="${LT_RATE:-100}"
DURATION="${LT_DURATION:-60}"
START_DELAY="${LT_START_DELAY:-4}"
MODE="${LT_MODE:-open-loop}"
if [ "$MODE" = "open-loop" ]; then
  USERS="${LT_USERS:-1}"
  SPAWN_RATE="${LT_SPAWN_RATE:-1}"
  RUN_TIME="${LT_RUN_TIME:-180s}"
else
  USERS="${LT_USERS:-200}"
  SPAWN_RATE="${LT_SPAWN_RATE:-100}"
  RUN_TIME="${LT_RUN_TIME:-100s}"
fi

if [ ! -x "$LOCUST" ]; then
  echo "Locust not found at $LOCUST; install load_tests/requirements.txt into .venv312" >&2
  exit 1
fi
for container in "$APP_CONTAINER" "$DB_CONTAINER" "$ELECTROCO_CONTAINER" "$AQUACO_CONTAINER" "$TOPUPNET_CONTAINER"; do
  if ! docker ps --format '{{.Names}}' | grep -qx "$container"; then
    echo "Disposable load-test container $container is not running. Start the stack first." >&2
    exit 1
  fi
done

if [ "${LT_SKIP_SETUP:-0}" != "1" ]; then
  echo "[benchmark] preparing data through isolated APIs (no reset calls)..."
  PAYLINK_LT_PREFIX="$PREFIX" "$PY" "$ROOT/load_tests/setup_data.py" \
    --base-url "$BASE_URL" \
    --electroco-url "$ELECTROCO_URL" \
    --manifest "$MANIFEST"
else
  echo "[benchmark] LT_SKIP_SETUP=1: using existing manifest (no setup/reset calls)"
fi

RUN_ID="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["run_id"])' "$MANIFEST")"
RESULTS_DIR="$RESULTS_ROOT/$RUN_ID"
if [ -e "$RESULTS_DIR" ]; then
  echo "Results directory already exists: $RESULTS_DIR" >&2
  exit 1
fi
mkdir -p "$RESULTS_DIR" "$REPORTS_DIR"
REPORT_PATH="$REPORTS_DIR/electroco-100rps-$RUN_ID.md"
if [ -e "$REPORT_PATH" ]; then
  echo "Report already exists: $REPORT_PATH" >&2
  exit 1
fi

{
  echo "run_id=$RUN_ID"
  echo "started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "base_url=$BASE_URL"
  echo "electroco_url=$ELECTROCO_URL"
  echo "manifest=$MANIFEST"
  echo "rate=$RATE"
  echo "duration=$DURATION"
  echo "mode=$MODE"
  echo "start_delay=$START_DELAY"
  echo "users=$USERS"
  echo "spawn_rate=$SPAWN_RATE"
  echo "run_time=$RUN_TIME"
  echo "locust_command=$LOCUST -f $ROOT/load_tests/locustfile.py --headless --users $USERS --spawn-rate $SPAWN_RATE --run-time $RUN_TIME --csv $RESULTS_DIR/locust --logfile $RESULTS_DIR/locust.log --loglevel INFO"
  echo "--- host ---"
  nproc
  free -h
  echo "--- load-test containers ---"
  docker ps --filter "name=${PREFIX}-" --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
  echo "--- git ---"
  git -C "$ROOT" rev-parse HEAD
  echo "--- versions ---"
  "$LOCUST" --version
  "$PY" --version
} > "$RESULTS_DIR/environment.txt"

STOP_FILE="$RESULTS_DIR/monitor.stop"
PID_FILE="$RESULTS_DIR/locust.pid"
rm -f "$STOP_FILE" "$PID_FILE"

"$PY" "$ROOT/load_tests/monitor.py" \
  --out "$RESULTS_DIR/monitor.csv" \
  --stop-file "$STOP_FILE" \
  --pid-file "$PID_FILE" \
  --interval 2 \
  --prefix "$PREFIX" \
  --db-container "$DB_CONTAINER" \
  --db-user paylink_lt \
  --db-name paylink_lt > "$RESULTS_DIR/monitor.log" 2>&1 &
MONITOR_PID=$!
sleep 0.2

echo "[benchmark] starting Locust: mode=$MODE, $USERS users, $SPAWN_RATE spawn/s, $RUN_TIME, rate=$RATE/s for ${DURATION}s"
LT_MANIFEST="$MANIFEST" \
LT_RESULTS_DIR="$RESULTS_DIR" \
LT_MODE="$MODE" \
LT_RATE="$RATE" \
LT_DURATION="$DURATION" \
LT_START_DELAY="$START_DELAY" \
LT_USERS="$USERS" \
"$LOCUST" -f "$ROOT/load_tests/locustfile.py" \
  --headless \
  --users "$USERS" \
  --spawn-rate "$SPAWN_RATE" \
  --run-time "$RUN_TIME" \
  --csv "$RESULTS_DIR/locust" \
  --logfile "$RESULTS_DIR/locust.log" \
  --loglevel INFO > "$RESULTS_DIR/locust.stdout.log" 2>&1 &
LOCUST_PID=$!
echo "$LOCUST_PID" > "$PID_FILE"

set +e
wait "$LOCUST_PID"
LOCUST_RC=$?
set -e
echo "$LOCUST_RC" > "$RESULTS_DIR/locust.exitcode"
touch "$STOP_FILE"
wait "$MONITOR_PID" || true

echo "[benchmark] saving container logs..."
docker logs "$APP_CONTAINER" > "$RESULTS_DIR/app.log" 2>&1 || true
docker logs "$DB_CONTAINER" > "$RESULTS_DIR/db.log" 2>&1 || true
docker logs "$ELECTROCO_CONTAINER" > "$RESULTS_DIR/electroco.log" 2>&1 || true
docker logs "$AQUACO_CONTAINER" > "$RESULTS_DIR/aquaco.log" 2>&1 || true
docker logs "$TOPUPNET_CONTAINER" > "$RESULTS_DIR/topupnet.log" 2>&1 || true

sleep 2
echo "[benchmark] Locust exit code=$LOCUST_RC; building report..."
"$PY" "$ROOT/load_tests/build_report.py" \
  --manifest "$MANIFEST" \
  --results-dir "$RESULTS_DIR" \
  --report-out "$REPORT_PATH" \
  --db-container "$DB_CONTAINER" \
  --db-user paylink_lt \
  --db-name paylink_lt

if [ "$LOCUST_RC" -ne 0 ]; then
  echo "[benchmark] Locust exited non-zero ($LOCUST_RC); report still generated." >&2
fi
echo "[benchmark] report: $REPORT_PATH"
exit "$LOCUST_RC"

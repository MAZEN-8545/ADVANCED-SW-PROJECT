# PayLink Locust load test (NFR-2 ElectroCo profile)

This directory contains a reproducible Locust benchmark that measures whether PayLink
sustains **100 payment requests/s for 60 continuous seconds (6,000 payment attempts)**
through the real payment pipeline against fresh, disposable PostgreSQL and mock-biller
containers.

The benchmark profile mirrors the existing k6 scenario
`tests/performance/electroco_payments.js`:

- 1,200 payers × 5 payments per payer = 6,000 unique payment flows (unique meters
  `20000000`–`20005999` with the default settings).
- Each flow uses the exact public sequence:
  1. `POST /api/payments/inquiries` with `Authorization: Bearer <token>` (expects HTTP 201)
  2. `POST /api/payments` with the same bearer token and a unique `Idempotency-Key`
     (expects HTTP 200, payment status `Completed`)
- Fee rule `electroco-prepaid`: fixed `2.50` EGP per payment; bill `350.00` EGP;
  total `352.50` EGP per payment; 1,200 wallets funded with `2000.00` EGP each.

Payment attempts are always reported separately from inquiry throughput. Inquiries are
never counted as payments.

## Safety rules

- **Never run this against the normal development or production database/stack.**
  The scripts refuse to reuse mocks via reset endpoints and use additive APIs only.
- Every run gets its own dedicated disposable stack prefix and host ports. The
  disposable PostgreSQL container has **no named volume**, so its data disappears when
  that container is removed.
- No `/control/reset` or `/control/reset_state` calls are made. ElectroCo meters are
  added with `POST /control/meters`; the setup script fails if the mock was not fresh
  instead of resetting it.
- Run one benchmark per fresh stack. Do not reuse a database/mock stack that already has
  payments or meters from a prior run; start a new prefix/ports (or obtain approval to
  remove only the old disposable prefix).
- Container removal is destructive cleanup. Document it and obtain user approval before
  running `load_tests/stack.sh stop` or `docker rm`.

## Prerequisites

- Docker Engine with the repository already able to build the app and mock images.
- Python 3.12 virtual environment at `.venv312` with the dependencies installed:

```bash
python3 -m venv .venv312
.venv312/bin/pip install -r load_tests/requirements.txt
# requirements: locust==2.48.0, httpx==0.28.1
```

- Free localhost ports for the disposable stack (pick a unique set per parallel stack).
  Examples below use prefix `paylink-lt3`:
  - API `18020`
  - PostgreSQL `55435`
  - ElectroCo `19201`, AquaCo `19202`, TopUpNet `19203`

## 1. Start a fresh disposable stack

```bash
export PAYLINK_LT_PREFIX=paylink-lt3
export PAYLINK_LT_APP_PORT=18020
export PAYLINK_LT_DB_PORT=55435
export PAYLINK_LT_ELECTROCO_PORT=19201
export PAYLINK_LT_AQUACO_PORT=19202
export PAYLINK_LT_TOPUPNET_PORT=19203

bash load_tests/stack.sh start
```

`stack.sh start` builds the app/mock images, creates the isolated network
`${PAYLINK_LT_PREFIX}-net`, starts `${PREFIX}-db` (no volume), the three mock billers and
`${PREFIX}-app`, and waits for `/health`. Container defaults for the prefix `paylink-lt`
use ports `18000`, `55433`, and `19001`–`19003`.

## 2. Run the benchmark

The benchmark script runs setup, Locust, the resource monitor, container log capture and
report generation. It refuses to overwrite an existing results directory or report.

```bash
export PAYLINK_LT_PREFIX=paylink-lt3
export PAYLINK_LT_APP_PORT=18020
export PAYLINK_LT_DB_PORT=55435
export PAYLINK_LT_ELECTROCO_PORT=19201
export PAYLINK_LT_AQUACO_PORT=19202
export PAYLINK_LT_TOPUPNET_PORT=19203
export PAYLINK_LT_BASE_URL=http://127.0.0.1:18020
export PAYLINK_LT_ELECTROCO_URL=http://127.0.0.1:19201
export LT_MANIFEST="$PWD/load_tests/data/manifest-lt3.json"

bash load_tests/run_benchmark.sh
```

`run_benchmark.sh` performs:

1. `load_tests/setup_data.py` against the disposable APIs:
   - mint an admin token using the disposable stack's auth secret
   - configure the `electroco-prepaid` fixed fee rule (`2.50` EGP)
   - register 6,000 unique ElectroCo meters additively (no reset)
   - register 1,200 customer accounts, issue one customer bearer token each, and fund
     each wallet with `2000.00` EGP using unique top-up idempotency keys
   - write the payer/token/manifest file (mode `0600`) with a new `run_id`
2. Start the Locust run and `load_tests/monitor.py` resource sampler.
3. Save flow records, Locust CSV/logs, container logs, and the monitor CSV under
   `load_tests/results/<run_id>/`.
4. Run `load_tests/build_report.py` to query PostgreSQL read-only, fetch the mock
   settlement CSV, write `summary.json`, and generate a new Markdown report under
   `load_tests/reports/electroco-100rps-<run_id>.md`.

Note: if Locust observes request failures/timeouts, Locust exits with code `1`; this is
expected for an overloaded/failed target. `run_benchmark.sh` still saves artifacts and
generates the report, then exits with Locust's code. It does not treat that as a harness
crash. Inspect the report and `locust.log` for details.

### Pacing modes and defaults

| Variable | Default | Meaning |
|---|---|---|
| `LT_MODE` | `open-loop` | `open-loop`: one coordinator greenlet offers one flow per 10 ms slot at 100 flows/s for 60 s using a shared HTTP connection pool; slow responses never skip later slots. `closed-loop`: fixed Locust user pool (200 users matching k6 `maxVUs=200`); busy users cause later scheduled slots to be missed/dropped. |
| `LT_RATE` | `100` | Flow slots offered per second. |
| `LT_DURATION` | `60` | Measurement window in seconds. |
| `LT_START_DELAY` | `4` | Seconds between Locust test start and the measurement window start. |
| `LT_READ_TIMEOUT` / `LT_CONNECT_TIMEOUT` | `15` / `5` | Per-request client read/connect timeouts in seconds. |
| `LT_FLOWS` | `6000` (manifest total) | Override only for short smoke tests. |
| `LT_INDEX_OFFSET` | `0` | Start offset into manifest flows (only for smoke tests on already-dirty disposable data). |
| `LT_USERS` / `LT_SPAWN_RATE` | `1` / `1` open-loop; `200` / `100` closed-loop | Locust user settings. |
| `LT_RUN_TIME` | `180s` open-loop; `100s` closed-loop | Locust headless run time; must exceed delay + window + client flow timeout (and allow spawned open-loop flows to finish before shutdown). |
| `LT_MANIFEST` | `load_tests/data/manifest.json` | Output manifest path for setup and input for Locust/report. |
| `LT_SKIP_SETUP` | `0` | Set `1` only for a run that already prepared data. |
| `LT_RESULTS_ROOT` / `LT_REPORTS_DIR` | `load_tests/results` / `load_tests/reports` | Artifact roots. |
| `PAYLINK_LT_PREFIX` | `paylink-lt` | Container/resource name prefix. |
| `PAYLINK_LT_BASE_URL` / `PAYLINK_LT_ELECTROCO_URL` | `http://127.0.0.1:18000` / `...:19001` | API and ElectroCo endpoints. |

To reproduce the k6-style closed-loop cap (`maxVUs=200`), run with
`LT_MODE=closed-loop LT_USERS=200 LT_SPAWN_RATE=100 LT_RUN_TIME=100s bash load_tests/run_benchmark.sh`.

## 3. Metric definitions and interpretation

### Throughput and outcome vocabulary

- **Scheduled flow slots:** 6,000 target slots (100/s × 60 s).
- **Flow slots started:** number of flows spawned/started by the client (each begins an
  inquiry attempt). In open-loop mode all 6,000 slots are started; in closed-loop mode
  missed slots are those that could not be claimed because all configured users were
  busy.
- **Flow slots started vs flow records written:** the scheduler may spawn a flow task
  slightly before its HTTP request starts; if Locust's run time ends while an open-loop
  flow is still in flight, it can be cancelled without a JSONL record. These are reported
  as spawned-without-record separately from scheduled/started slots. Under host/event-loop
  saturation, open-loop pacing can also drift past the nominal 60 s window; flow start
  span and recorded starts after the window are reported so the actual offered timing is
  visible.
- **Inquiry HTTP 201:** inquiry response that returned a parseable `reference`; only
  these flows can proceed to `POST /api/payments`.
- **Submitted payment attempts:** HTTP `POST /api/payments` requests initiated by the
  client (recorded in `flows.jsonl` when `payment_started_epoch` is set).
- **Accepted by API:** payment attempts whose client received HTTP 200.
- **DB final outcomes:** authoritative PostgreSQL `payments.status` rows matching the
  run's idempotency-key prefix: `Completed`, `Failed`, `Rejected`, `Refunded` (plus any
  other statuses stored). `Refunded` here is the synchronous biller-failure fund-release
  path (`SentToBiller → Failed → Refunded`), not an approved customer refund request.
- **Client-completed:** payment response body had `status = "Completed"`.
- **Error/timeout:** transport error, client timeout (status `0` / `NO_RESPONSE`), or
  non-expected HTTP status. In open-loop overload, a request that times out on the
  client may still be processed by the server afterward; DB rows are a snapshot taken
  shortly after Locust exits and queued inquiries may still be draining.
- **Latency:** client-observed milliseconds for inquiry HTTP, payment HTTP (all timed
  attempts and HTTP 200 accepted separately), and end-to-end flow; report includes
  count, average, median, P95, P99, and max.
- **Rate definitions in reports:**
  - *inside-window ÷ duration* — attempts or DB completions whose timestamps fall in
    the 60 s measurement window, divided by 60 s.
  - *actual-span* — total attempts divided by first→last attempt span (or DB
    completions divided by first payment row→last completion span). This shows the real
    spread when throughput decays or drains slowly.
  - *normalized attempts ÷ 60 s* — total attempts divided by 60 s; shown only as a
    normalized count, not as an actual sustained rate.

### Target checks

The report applies the existing k6 NFR-2 thresholds and the requested throughput target:

- 6,000 flow slots started (open-loop target) and at least 6,000 payment attempts
  submitted inside the 60 s window (100/s).
- Payment completion count (`Completed`) ≥ 6,000 (target completion rate 100%).
- Payment HTTP P95 < 1,500 ms, inquiry HTTP P95 < 1,500 ms, flow P95 < 1,500 ms.
- Attempted-flow error rate < 1% (not `Completed` / started flow records).
- Payment HTTP/transport errors = 0.

A run meets the throughput target only if at least 6,000 payment attempts occur inside
the 60 s window and at least 6,000 payments finish `Completed` in PostgreSQL. If fewer
attempts are submitted (for example because inquiries time out in open-loop overload, or
slots are dropped in closed-loop mode), the target is **not met** even if all submitted
payments succeed.

The report also contains observed bottleneck evidence from container/host CPU and
memory, PostgreSQL connection/error metrics, mock logs, and comparative latency, plus
the observed code-path contributors (single Uvicorn worker, synchronous SQLAlchemy work
offloaded to threadpool, and shared platform-wallet fee-income row locking).

## Recorded benchmark runs (uncommitted artifacts)

All reports are kept as separate files; none of the existing reports were overwritten.

- Final open-loop run `20261219-130359-2abf` (fresh `paylink-lt3`, 100/s slots offered
  open-loop for 60 s): `load_tests/reports/electroco-100rps-20261219-130359-2abf-final.md`
  (corrected report with windowed/span rates and diagnosis). The earlier raw-generated
  report `load_tests/reports/electroco-100rps-20261219-130359-2abf.md` is preserved too.
  Result: target **not met** — 151 payment attempts, 151 DB `Completed`, 0 failed/refunded;
  payment P95 18,158.2 ms, inquiry P95 73,871.4 ms.
- Closed-loop capped run `20261219-124855-affb` (fresh `paylink-lt2`, k6-style 200-user
  cap): `load_tests/reports/electroco-100rps-20261219-124855-affb.md`. Result: target not
  met — 623 payment attempts, 623 DB `Completed`.
- Exploratory invalid harness run `20261219-123731-f094`:
  `load_tests/reports/electroco-100rps-20261219-123731-f094.md` (kept for history; invalid
  exploratory result).

## Safety notes on generated data

- Setup uses additive public/admin APIs only. It never truncates tables or calls mock
  reset endpoints.
- The disposable stack's auth secret is a load-test-only value in `stack.sh`; it is not
  the development or production secret.
- The generated manifest contains live customer bearer tokens for the disposable stack.
  It is written with mode `0600` and `load_tests/data/` is ignored by `.gitignore`.
- Existing reports and results must not be overwritten:
  `build_report.py` and `run_benchmark.sh` refuse to replace an existing report/results
  directory. Use a new run/manifest for every new report.

## 4. Cleanup (destructive — needs approval)

When you want to remove only a disposable load-test stack:

```bash
export PAYLINK_LT_PREFIX=paylink-lt3
bash load_tests/stack.sh stop
```

`stack.sh stop` removes exactly the `${PREFIX}-*` containers (with their anonymous
volumes) and the `${PREFIX}-net` network. It does not touch the development stack,
`paylink-lt`/`paylink-lt2`, or any other prefix. Because this permanently deletes the
disposable database and mocks, obtain user approval first and archive desired reports
and summaries before removal.

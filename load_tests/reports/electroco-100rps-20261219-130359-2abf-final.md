# PayLink load-test report — 20261219-130359-2abf

- Generated: 2026-12-19T13:10:20.460573+00:00
- Target: **100 payment flows/s for 60 s** (6,000 payment attempts / confirmations)
- Isolated API: `http://127.0.0.1:18020`
- Isolated ElectroCo mock: `http://127.0.0.1:19201`
- Service: `electroco-prepaid` (bill `350.00` EGP + fee `2.50` EGP = `352.50` EGP)
- Result: **100 payment requests/s sustained for 60 s: no**; NFR-2 thresholds met: no
- Measured payment attempts: **151** (target 6,000); DB Completed: **151** (target 6,000)

## Environment and method

- Dedicated disposable containers with prefix `paylink-lt3`: `paylink-lt3-app`, `paylink-lt3-db` (no named volume), `paylink-lt3-electroco`, `paylink-lt3-aquaco`, `paylink-lt3-topupnet`. API: `http://127.0.0.1:18020`; ElectroCo mock: `http://127.0.0.1:19201`. The normal development stack/database on ports 8000/5432/9001-9003 was not touched.
- Fresh mocks started with empty in-memory state. No mock reset endpoints (`/control/reset`, `/control/reset_state`) were called. ElectroCo meters were added with `POST /control/meters`.
- Data prepared: 1,200 payers × 5 payments = 6,000; 6,000 unique meters `20000000`–`20005999`; each wallet funded with `2000.00` EGP; admin fee rule `electroco-prepaid` = fixed `2.50` EGP.
- Locust ran in **open-loop constant-arrival** mode: one coordinator greenlet scheduled one flow per 10 ms slot (100 flows/s for 60 s) using a shared HTTP connection pool, so a slow response did not skip later slots. Every scheduled flow slot was started independently. Each started flow performs the real sequence `POST /api/payments/inquiries` (expects 201) then `POST /api/payments` (expects 200) with `Authorization: Bearer <customer token>` and a unique `Idempotency-Key`. A flow whose inquiry did not return a reference within the client timeout has no payment request to send; inquiry-only timeouts are reported separately and are never counted as payment attempts.
- Client request timeout: connect 5.00 s, read 15.00 s. Client JSONL records are the source for client-observed outcomes and latency; final payment statuses are checked in PostgreSQL. Inquiries are never counted as payments.

## Throughput and outcomes

| Metric | Value |
|---|---:|
| Mode | `open-loop` |
| Scheduled flow slots (target) | 6,000 |
| Flow slots started (scheduler spawned task) | 6,000 |
| Flow slots not started / dropped | 0 |
| Flow records written (client outcomes captured) | 5,969 |
| Spawned flows without record (cancelled at shutdown) | 31 |
| Flow start span (first→last recorded flow start) | 64.43 s |
| Flow starts / actual start span | 92.64 /s |
| Recorded flow starts after 60 s window | 722 |
| Inquiry requests submitted | 5,969 |
| Inquiry HTTP 201 (reference returned) | 151 |
| Inquiry HTTP/transport errors/timeouts | 5,818 |
| Payment HTTP requests submitted (attempts) | 151 |
| Payment HTTP 200 accepted | 100 |
| Payment HTTP/transport errors/timeouts | 51 |
| Payment attempts inside the 60 s window | 130 |
| Payment attempts / 60 s window (inside-window ÷ duration) | 2.17 /s |
| Payment attempts ÷ 60 s (normalized, not an actual-span rate) | 2.52 /s |
| Payment attempts / actual attempt span | 2.43 /s |
| First→last payment attempt span | 62.02 s |
| DB Completed inside the 60 s window | 130 |
| DB Completed / 60 s window (inside-window ÷ duration) | 2.17 /s |
| DB Completed / actual completion span | 2.20 /s |
| First payment row → last DB completion span | 68.76 s |
| DB final Completed (successful) | 151 |
| DB final Failed | 0 |
| DB final Rejected (fraud/insufficient funds) | 0 |
| DB final Refunded (failed biller/hold released) | 0 |
| DB payments total for this run | 151 |
| Offered/measurement window | 60.00 s |
| Client-completed flows (response status Completed) | 100 |
| Attempted-flow error rate (not Completed / flow records) | 98.325% |
| Payment-attempt error rate (not Completed / payment attempts) | 33.775% |
| Target completion rate (Completed / 6,000) | 1.667% |

Offered/actual payment-attempts timeline:

- Measurement window: `1797685492.316` → `1797685552.316` epoch
- Open-loop offered slots: 6,000 scheduled at 100/s; 6,000 flows started; 31 spawned flows had no record written (cancelled at Locust run-time cutoff); 722 recorded flow starts occurred after the nominal 60 s window
- Payment attempts inside the 60 s window: 130; per-second buckets (60 buckets): min 0, max 37, empty buckets 46
- DB Completed per-second buckets: min 0, max 14, empty buckets 33

Request lifecycle distinction:

- Flow slots scheduled (target 100/s × 60 s): **6,000**
- Flow slots started (scheduler spawned task): **6,000**
- Flow records written (client outcome captured): **5,969**
- Inquiry HTTP 201 references returned: **151**
- Submitted payment requests (HTTP POST /api/payments initiated): **151**
- Accepted by API (HTTP 200 response): **100**
- Completed in PostgreSQL (successful biller settlement): **151**
- Failed: **0**
- Rejected: **0**
- Refunded: **0**

Client-observed payment response status counts:

- `Completed`: 100
- `NO_RESPONSE`: 51

Payment HTTP status counts: `{"0": 51, "200": 100}`
Inquiry HTTP status counts: `{"0": 5818, "201": 151}`

## Response-time latency (milliseconds)

| Series | Count | Avg | Median | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|---:|
| Payment HTTP (all attempts with a timed response) | 151 | 13,810.8 | 13,445.0 | 18,158.2 | 18,229.6 | 18,388.2 |
| Payment HTTP 200 (accepted) | 100 | 12,037.8 | 12,080.0 | 18,171.1 | 18,250.1 | 18,388.2 |
| Inquiry HTTP (all attempts) | 5,969 | 42,759.7 | 50,730.3 | 73,871.4 | 74,719.0 | 75,177.8 |
| End-to-end flow (inquiry + payment) | 5,969 | 43,109.4 | 50,730.3 | 73,875.8 | 74,719.2 | 75,177.8 |

Flow scheduling timeliness:

- Flow start minus scheduled slot: avg 7,175.2 ms, median 7,052.9 ms, P95 16,052.8 ms, max 17,114.2 ms

Locust CSV cross-check (Locust's own HTTP stats):

| Request name | Count | Failures | Avg ms | Median ms | P95 ms | P99 ms | Max ms | Requests/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `POST /api/payments` | 151 | 51 | 13810.794165304635 | 13000 | 18000 | 18000 | 18388.159160000214 | 1.0742818118238577 |
| `POST /api/payments/inquiries` | 5969 | 5818 | 42759.67699970461 | 51000 | 74000 | 75000 | 75177.78657400049 | 42.46614658792455 |
| `Aggregated` | 6120 | 5869 | 42045.41534807153 | 47000 | 74000 | 75000 | 75177.78657400049 | 43.54042839974841 |

## PostgreSQL authoritative results

| Final payment status | Count | Amount sum EGP | Fee sum EGP |
|---|---:|---:|---:|
| `Completed` | 151 | 52850.00 | 377.50 |

Payment row reason breakdown:

- `Completed` / `biller confirmed`: 151

- Payment inquiries stored (not counted as payments): **4,018**
- Fraud attempts recorded by reason: `{"allowed": 151}`
- Explicit refund requests: total 0; approved 0
- Wallet negative-available balance check: 0 negative of 1,201 wallets
- Biller distribution: `{"ELECTROCO": 151}`

Mock ElectroCo settlement CSV:

- Retrieved rows: 151; statuses: `{"SUCCESS": 151}`

- PG statistics: commits 21,009, rollbacks 5,793, deadlocks 0, temp files 0

## Errors, pool, CPU and memory

Log-derived diagnostics:

- `app_tracebacks`: 0
- `app_queuepool_limit_errors`: 0
- `app_db_errors`: 0
- `app_http_5xx_lines`: 0
- `app_http_4xx_lines`: 0
- `pg_error_lines`: 0
- `electroco_tracebacks`: 0
- `aquaco_tracebacks`: 0
- `topupnet_tracebacks`: 0
- `locust_warnings_or_errors`: 2,275

Resource samples (54 samples, ~2 s interval):

| Metric | Avg | Min | Max |
|---|---:|---:|---:|
| Host CPU % | 99.2 | 97.5 | 100.0 |
| Host MemAvailable MB | 913.0 | 691.3 | 1,586.0 |
| Host load1 | 16.1 | 10.0 | 18.8 |
| PG connections (sampled) | 7.0 | 6.0 | 16.0 |
| PG active connections (sampled) | 1.4 | 1.0 | 7.0 |
| Locust process CPU % | 12.2 | 4.4 | 22.7 |
| Locust process RSS MB | 103.9 | 12.3 | 162.3 |
| app container CPU % | 37.5 | 0.5 | 59.5 |
| app container memory MB | 109.4 | 54.2 | 151.6 |
| db container CPU % | 6.2 | 0.0 | 18.3 |
| db container memory MB | 29.1 | 13.4 | 51.9 |
| electroco container CPU % | 1.4 | 0.1 | 4.3 |
| electroco container memory MB | 8.9 | 7.1 | 18.9 |
| aquaco container CPU % | 0.1 | 0.1 | 0.2 |
| aquaco container memory MB | 2.2 | 1.8 | 4.0 |
| topupnet container CPU % | 0.1 | 0.1 | 0.3 |
| topupnet container memory MB | 2.0 | 1.8 | 2.5 |

## Bottleneck diagnosis (observed evidence)

- **Application process throughput and shared-host CPU/request pile-up are the observed ceilings.** app CPU averaged 37.5% and peaked at 59.5% of one core; DB CPU averaged 6.2% (max 18.3%); ElectroCo CPU averaged 1.4% (max 4.3%). The host had 2 vCPUs with CPU avg 99.2% / max 100.0%, load1 avg 16.1 / max 18.8, and MemAvailable avg 913.0 MB (min 691.3 MB). The host was shared with other processes/stacks (desktop, IDE and earlier disposable stacks), so the host CPU figure is not attributable to this stack alone.
- **PostgreSQL and the ElectroCo mock were not the saturation point.** PG connections averaged 7.0 (max 16.0), active PG connections averaged 1.4 (max 7.0), PG error lines=0, deadlocks=0, app DB-errors=0, QueuePool-limit errors=0, app 5xx lines=0, ElectroCo tracebacks=0.
- **Measured outcome.** Inside the 60 s window there were 130 payment attempts (2.17/s); over the actual attempt span (62.02 s) the rate was 2.43/s; DB completions inside the window were 130 (2.17/s). Payment P95 was 18,158.2 ms and inquiry P95 was 73,871.4 ms (configured client read timeout 15.00 s; observed client durations exceeded it because gevent timer/event-loop wakeups were delayed under overload).
- **Client pacing also lagged under overload.** Recorded flow starts spanned 64.43 s (92.64 starts/s), 722 recorded starts occurred after the nominal 60 s window, and 31 spawned flows were cancelled at the Locust run-time cutoff before writing records (client JSONL 5,969 flows; 5,818 of 5,969 inquiry requests timed out/errored; 151 payment requests were sent). Locust warnings were urllib3 connection-pool-full discard warnings under overload.
- **Code-path contributors observed.** `scripts/entrypoint.sh` runs a single Uvicorn worker (`uvicorn app.main:app`, default one process). The payment endpoints are async but issue synchronous SQLAlchemy transactions via `run_in_threadpool` (`app/payment_processing/service.py`), so one Python process/GIL and the default AnyIO/SQLAlchemy pools limit throughput. Inspection also shows every completed settlement posts fee income to a shared platform wallet row with `SELECT ... FOR UPDATE` (`app/accounts_wallet/service.py`), serializing concurrent settlements; a supplementary diagnostic probe on a separate disposable stack (`paylink-lt`, 20 concurrent flows, not part of this run's counts) observed PostgreSQL `Lock/transactionid` and `Lock/tuple` wait samples on `SELECT wallets ...` queries.
- **Suggested optimizations for these observed issues (no business-logic changes proposed):** (1) benchmark and run on a dedicated host / free CPU and swap from unrelated stacks so the 2-vCPU host is not shared; (2) run multiple API worker processes behind the proxy to use multiple cores and size the SQLAlchemy pool per worker, then re-measure; (3) profile the single-process payment path to find per-request Python/JSON/SQL CPU cost and reduce it; (4) instrument the shared platform-wallet fee-income row lock (`pg_stat_activity` wait events) and consider reducing lock hold time or sharding/batching fee posting while preserving the same ledger invariants; (5) keep the load generator on a separate host/process (or use an async client) for final capacity validation, and give Locust enough run time for every spawned flow to finish before shutdown.

## Target checks (existing k6 NFR-2 thresholds and measured rates)

| Check | Target | Measured | Pass |
|---|---:|---:|---|
| Scheduled flow slots started (target 6,000) | >= 6000 | 6000 started / 6000 | yes |
| Payment attempts submitted over 60 s (100/s target) | >= 6000 (100/s) | 151 total; 130 in window (2.17/s window; 2.43/s over 62.02s span) | no |
| Payments completed (DB, ≥ 6,000) | >= 6000 | 151 (2.17/s in window; 2.20/s over 68.76s span) | no |
| Flow records written (client observations) | >= 6000 | 5969 recorded (31 spawned without record) | no |
| Target completion rate (Completed / 6,000) | 100% | 1.667% | no |
| Payment HTTP P95 | < 1500 ms | 18,158.2 ms | no |
| Inquiry HTTP P95 | < 1500 ms | 73,871.4 ms | no |
| Flow P95 (inquiry + payment) | < 1500 ms | 73,875.8 ms | no |
| Attempted-flow error rate (not Completed) | < 1% | 98.325% | no |
| Payment HTTP/transport errors | 0 | 51 | no |

## Limitations and interpretation

- This is a local single-host run: Locust, the API, PostgreSQL and all mocks shared a 2-vCPU / ~3.3 GiB host in Docker. The host was also running unrelated desktop processes and earlier disposable stacks; host CPU was saturated during measurement, so results are launch-blocking evidence for this shared-host configuration, not isolated capacity.
- The API runs one Uvicorn worker with default SQLAlchemy pool settings (no explicit pool_size/overflow override). The payment flow uses real API endpoints, real PostgreSQL transactions, the real ElectroCo v2 adapter and mock ElectroCo HTTP responses; AquaCo/TopUpNet were running but not targeted by this ElectroCo scenario.
- `Refunded` in this scenario means the synchronous biller failure path released the held funds (status transitioned `SentToBiller`→`Failed`→`Refunded`); it is not an approved customer refund request (see explicit refund request count above).
- Payer velocity rule allows 5 attempts per payer in a sliding 60 s window; the schedule interleaves 1,200 payers (5 payments each) so each payer's payments are about 12 s apart and each wallet has 2,000 EGP for 5 × 352.50 EGP.
- In open-loop overload, the client continues offering 100 flow slots/s even after the server saturates; `Payment HTTP/transport errors/timeouts` includes requests that timed out at the client timeout and therefore may still have been processed server-side afterward. Payment attempts only count flows whose inquiry returned a reference so the payment request could be sent. DB status rows are queried shortly after Locust exits; queued timed-out inquiries may still drain afterward, so the stored inquiry count is a snapshot and payment outcomes should be read with the span/pending notes above.
- Results apply only to this disposable stack, host and configuration; they are not production capacity evidence.

## Artifacts

- Raw flow records: `load_tests/results/20261219-130359-2abf/flows.jsonl`
- Schedule metadata: `load_tests/results/20261219-130359-2abf/schedule.json`
- Locust CSV/logs: `load_tests/results/20261219-130359-2abf`
- Machine summary: `load_tests/results/20261219-130359-2abf/summary.json`
- Saved logs: app.log, db.log, electroco.log, aquaco.log, topupnet.log, locust.log, monitor.csv, electroco_settlements.csv

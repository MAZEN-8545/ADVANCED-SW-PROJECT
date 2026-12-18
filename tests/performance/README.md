# Performance load scenario (NFR-2)

[`electroco_payments.js`](electroco_payments.js) is the k6 scenario for NFR-2:

- sustained **100 payments/s for 60 s** (6,000 completed ElectroCo payments),
- p95 latency **at most 1.5 s** for the inquiry+payment flow and for each HTTP step,
- error rate **below 1%**.

It is a scenario and threshold definition, not evidence that the target was met.
No k6 run has been recorded in this repository because the `k6` binary is not
available in the development environment. Record real output from a dedicated
stack before quoting a measured throughput or latency in the final report.

## Why the scenario uses many payers and unique meters

The default business rules affect how a load test can generate 6,000 successful
payments:

- Fraud Checks allows 5 payment attempts per payer in a sliding 60 s window and
  blocks the 6th for 10 minutes. The scenario therefore creates 1,200 payers and
  submits exactly 5 payments per payer.
- A basic account's daily bill-amount limit is 5,000 EGP. Five ElectroCo bills of
  350.00 EGP total 1,750.00 EGP, below the limit; each wallet is topped up with
  2,000.00 EGP to cover 5 × (350.00 bill + 2.50 fee) = 1,762.50 EGP.
- ElectroCo rejects a second payment for the same meter with `ALREADY_PAID`.
  Setup registers 6,000 fresh 8-digit meters through the additive
  `POST /control/meters` mock control endpoint and each virtual user iteration
  uses one unique meter.

The setup stage resets ElectroCo's in-memory state with `POST /control/reset` and
`POST /control/reset_state`, then registers customers, issues tokens and tops up
wallets through the public API. Run it only against a dedicated local stack.

## Commands (Docker Compose stack)

```sh
docker compose up -d --build --wait
# Wait until /health returns 200; the entrypoint applies migrations and seeds the demo catalog.
curl -fsS http://localhost:8000/health

# k6 is not in the repository; use a local binary or a k6 Docker image on the same network.
k6 run tests/performance/electroco_payments.js

# Example with a k6 container attached to the compose network, if the binary is unavailable:
docker run --rm --network paylink_default \
  -v "$PWD/tests/performance:/scripts:ro" grafana/k6 run /scripts/electroco_payments.js
```

When running k6 from a container, override the service addresses for that network:

```sh
docker run --rm --network paylink_default \
  -e BASE_URL=http://app:8000 \
  -e ELECTROCO_URL=http://electroco:9001 \
  -v "$PWD/tests/performance:/scripts:ro" grafana/k6 run /scripts/electroco_payments.js
```

Useful overrides: `PAYERS` (default 1200), `RATE` (default 100), `DURATION`
(default `60s`), `METER_START` (default `20000000`) and `TOP_UP_AMOUNT` (default
`2000.00`). Keep `PAYERS × 5` equal to `RATE × duration_seconds` when changing the
load profile so every threshold matches the intended run.

## Expected output

A passing run prints thresholds such as `payment_flow_duration p(95)<1500`,
`load_error_rate rate<0.01`, `payments_completed count>=6000` and an HTTP summary.
Copy the real `http_req_duration` and `http_reqs` lines into the Phase 2 report
only after the run completes. This repository does not claim those results yet.

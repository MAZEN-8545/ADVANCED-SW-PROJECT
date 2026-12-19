# PayLink

Bill-payment and wallet backend (Python 3.12, FastAPI, PostgreSQL). Year-work project.
Team: Elsawy, Mazen, Mokhtar, Yasser.

## Run it (target: two commands)

```
git clone <repo-url> && cd paylink
docker compose up --build
```

Then open http://localhost:8000/health and http://localhost:8000/docs.

`AUTH_TOKEN_SECRET` is supplied by `docker-compose.yml` (dev-only). A customer or
agent gets a bearer token from `POST /auth/token` using their registered phone
number:

```
curl -s -X POST localhost:8000/accounts/customers \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001","display_name":"Demo"}'
curl -s -X POST localhost:8000/auth/token \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001"}'
```

Mint a staff/admin token inside the container with
`docker compose exec app python scripts/issue_token.py --role admin`. See
[Authentication status](docs/payment-api.md#owner-bindings) for details.

The Compose stack also starts RabbitMQ and enables the optional payment-notification
bridge for the API (`BROKER_ENABLED=true`). A local process without RabbitMQ keeps
the default local outbox handoff (`BROKER_ENABLED=false`). SMS, Push and Email use
simulated providers; Email is composed and dispatched alongside SMS and Push.

For the Phase 2 payment routes, PostgreSQL tests and module bindings, see [Payment Processing API and integration](docs/payment-api.md). For public catalog reads and admin-only catalog writes, see [Biller Catalog API](docs/catalog-api.md). For customer verification upgrades, support/admin account blocking and the Accounts & Wallet boundary, see [Accounts & Wallet API](docs/accounts-wallet-api.md). For startup, migrations, RabbitMQ settings, demo seeding and rollback, see the [deployment guide](docs/deployment.md); for the deployment options and trade-offs, see the [deployment comparison](docs/deployment-comparison.md); for an 8-minute demo walkthrough, see the [demo script](docs/demo-script.md); for the Phase 2 status and unrun verification items, see the [final report](docs/phase-2-final-report.md). The NFR-2 load scenario is in [`tests/performance/`](tests/performance/README.md), and the hard-case evidence map is in [`tests/hard_cases/README.md`](tests/hard_cases/README.md).

## Layout

| Path | Purpose |
| --- | --- |
| `app/<module>/` | One package per module (accounts_wallet, biller_catalog, payment_processing, biller_integration, fees_commissions, notifications, fraud_checks, reconciliation) |
| `app/broker/` | Optional RabbitMQ adapter, versioned message envelope, outbox relay and idempotent notification consumer |
| `app/shared/` | Shared kernel: config, money helpers, DB session, event bus, audit |
| `mock_billers/` | ElectroCo, AquaCo, TopUpNet (and optional NetCo) mock servers |
| `migrations/` | Alembic migrations |
| `config/` | Default business rules |
| `tests/unit`, `tests/integration`, `tests/hard_cases` | Test suites (one hard-case test per brief section 2.7 case) |
| `docs/` | requirements, design diagrams, ADRs, deployment comparison, demo script, prompt log |

## Team rules

- `main` is protected: pull request, one approval from the listed reviewer, green CI. Nobody merges their own PR.
- Branches: `feat/<module>-<name>`, `test/...`, `docs/...`.
- Commits name the AI tool if it wrote more than half of the change, e.g. `feat(fees): tiered strategy [AI: Claude]`.
- Money is always `Decimal`, never `float`. Business rules live in configuration.

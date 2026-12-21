# PayLink

Bill-payment and wallet backend (Python 3.12, FastAPI, PostgreSQL). Year-work project.
Team: Elsawy, Mazen, Mokhtar, Yasser.

## Run it (target: two commands)

```
git clone <repo-url> && cd paylink
docker compose up --build
```

Then open http://localhost:8000/health and http://localhost:8000/docs.

`AUTH_TOKEN_SECRET` is supplied by `docker-compose.yml` (dev-only). Customers and
agents register with an Egyptian mobile number and a password (8-128 characters at
registration; passwords are stored only as salted PBKDF2-HMAC-SHA256 hashes). Phone
numbers must be exactly 11 digits starting with `010`, `011`, `012`, or `015`
(`^01[0125][0-9]{8}$`), are never trimmed or truncated, and invalid input returns:
`Enter a valid Egyptian mobile number: 11 digits starting with 010, 011, 012, or 015.`
They obtain a bearer token from `POST /auth/token` with the same phone number and
password:

```
curl -s -X POST localhost:8000/accounts/customers \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001","password":"CorrectHorse1!","display_name":"Demo"}'
curl -s -X POST localhost:8000/auth/token \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001","password":"CorrectHorse1!"}'
```

Authentication migrations are additive: `0015_account_password_hash` adds the nullable
`accounts.password_hash`, `0016_inquiry_customer_details` adds persisted biller customer
name/currency on inquiries, and `0017_admin_accounts` creates the separate
`admin_accounts` table for Admin Portal staff (following the broker migration
`0014_broker`). These migrations are **not** applied
automatically by runtime code or provisioning scripts; apply them explicitly with
`alembic upgrade head` (the Compose entrypoint also applies migrations on startup).
Existing accounts created before `0015` have no password hash and cannot sign in until an
operator provisions a password.

### Admin Portal

The separate staff portal runs in the same frontend at `/admin/login` and stores its
session separately from customer sessions. There is **no public admin registration**
and no hard-coded production credentials. After applying migrations, provision the first
staff account from the repository root (or inside the `app` container):

```
python scripts/create_admin.py --username admin --display-name "Local Admin"
# non-interactive: read the password from an environment variable instead of a prompt
PAYLINK_ADMIN_PASSWORD='choose-a-strong-password' \
  python scripts/create_admin.py --username ops.admin --role admin \
  --display-name "Operations Admin" --password-env PAYLINK_ADMIN_PASSWORD
# support account confined to the refund queue:
PAYLINK_ADMIN_PASSWORD='choose-a-strong-password' \
  python scripts/create_admin.py --username support --role support \
  --display-name "Support Desk" --password-env PAYLINK_ADMIN_PASSWORD
```

Inside Compose, prefix the command with `docker compose exec app`. The script validates
the username/password, stores only a PBKDF2-HMAC-SHA256 hash, appends an audit row, never
prints the password or hash, and refuses duplicate usernames unless `--update` is passed.
Staff sign in at `http://localhost:5173/admin/login` with `POST /auth/admin/token`.
Administrators can manage dashboard stats, customers, agents, payments, read-only
refunds, catalog, fees/commission, limits and fraud velocity, and audit logs. Support
accounts are confined to the support refund queue and approve refunds through the
support-only endpoint. The legacy `scripts/issue_token.py --role admin|support` helper is
still available for local development tokens. See
[Authentication status](docs/payment-api.md#owner-bindings) and the
[deployment guide](docs/deployment.md) for details.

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
| `app/shared/` | Shared kernel: config, money helpers, DB session, event bus, audit, password hashing, Egyptian phone validation |
| `app/admin/` | Persistent staff accounts, Admin Portal authentication, provisioning and admin read APIs |
| `frontend/` | React/TypeScript customer portal and separate Admin Portal (see [`frontend/README.md`](frontend/README.md)) |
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

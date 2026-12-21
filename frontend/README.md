# PayLink Frontend (Customer Portal + Admin Portal)

Frontend for the PayLink bill-payment and wallet backend. It is built with React 18,
TypeScript, Vite, Tailwind CSS, shadcn/ui-style Radix primitives, React Router 7, TanStack
Query, Axios, React Hook Form and Zod. It hosts two session-isolated portals in one SPA:

- **Customer Portal** (`/login`, `/register`, `/`, `/wallet`, `/pay-bills`, `/payments`, ...):
  Egyptian mobile + password sign-in and registration, wallet balance and card top-ups,
  paginated ledger, biller catalog → dynamic fields → inquiry with biller customer details →
  confirmation → result, payment history, payment details/events and refund requests.
- **Admin Portal** (`/admin/login`, `/admin/*`): separate staff authentication and session
  storage for provisioned `admin`/`support` accounts. Administrators get database-backed
  dashboard/day stats, customer and agent management, payment search/details, read-only
  refunds, catalog management, fee/commission configuration, limits and fraud velocity
  configuration, and audit logs. Support accounts are confined to the support refund queue
  and approve refunds through the support-only endpoint; administrators cannot approve
  refunds from this portal. There is no public admin registration in the UI or backend.

## Quick start

Prerequisites:

- Node.js 20.19+ or 22.13+ (Node 22.12 also works; npm may print an `EBADENGINE` warning for
  a transitive ESLint dependency).
- A running PayLink backend. From the repository root:

```bash
docker compose up --build
# API health check: http://localhost:8000/health
# Provision a first Admin Portal account after migrations are applied:
# docker compose exec app python scripts/create_admin.py --username admin --display-name "Local Admin"
```

Start the frontend:

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
# Customer Portal: http://localhost:5173/login
# Admin Portal:    http://localhost:5173/admin/login
```

The backend does not send CORS headers, so the default setup calls the API on the same origin.
In development Vite proxies `/auth`, `/accounts`, `/wallet`, `/catalog`, `/api` and `/health`
to `VITE_DEV_API_PROXY_TARGET` (default `http://localhost:8000`).

For production, build with `npm run build` and serve `dist/` behind a reverse proxy that
routes the same API prefixes to the backend under one origin. Only set an absolute
`VITE_API_BASE_URL` when the backend origin allows CORS for the portal origin.

## Scripts

| Command | Purpose |
| --- | --- |
| `npm run dev` | Vite dev server with API proxy |
| `npm run build` | Type-check and create the production bundle in `dist/` |
| `npm run preview` | Preview the production build locally |
| `npm run typecheck` | TypeScript project check (`tsc -b --noEmit`) |
| `npm run lint` | ESLint (zero errors, zero warnings) |
| `npm test` | Unit and route-guard tests (skips live integration) |
| `npm run test:watch` | Vitest watch mode |
| `npm run test:live` | Opt-in live integration suite against a running stack |

`npm run test:live` uses the real backend at `http://localhost:8000` and the ElectroCo mock
control endpoint at `http://localhost:9001` (override with `PAYLINK_LIVE_API_URL` and
`PAYLINK_LIVE_ELECTROCO_URL`). It creates a unique test customer, card top-ups, payments and
mock biller meters, so run it only against a development or test stack.

## Environment

| Variable | Default | Used by | Description |
| --- | --- | --- | --- |
| `VITE_API_BASE_URL` | empty | browser | API origin. Empty means same origin. For cross-origin URLs the backend must enable CORS. |
| `VITE_DEV_API_PROXY_TARGET` | `http://localhost:8000` | Vite dev server | Target for the development proxy. |

See [`.env.example`](.env.example).

## Routes and screens

| Route | Access | Screen |
| --- | --- | --- |
| `/login` | Guest | Phone-number + password sign-in (`POST /auth/token`) |
| `/register` | Guest | Customer registration with password + automatic sign-in |
| `/` | Customer | Dashboard: balances, quick actions, recent transactions and payments |
| `/wallet` | Customer | Available/held balances, card top-up, agent cash info, paginated ledger |
| `/pay-bills` | Customer | Biller/service picker and full inquiry → confirm → result flow |
| `/payments` | Customer | Offset-paginated payment history |
| `/payments/:reference` | Customer | Payment receipt, status, event timeline and refund request |
| `/admin/login` | Admin guest | Dedicated provisioned username + password staff sign-in (`POST /auth/admin/token`) |
| `/admin` | Admin | Database-backed operations dashboard, outcome/revenue tiles and daily stats |
| `/admin/customers` | Admin | Search/filter/paginated customers, block/unblock confirmations and toasts |
| `/admin/agents` | Admin | Search/filter/paginated agents, create-agent dialog with Egyptian phone validation, block/unblock |
| `/admin/payments` | Admin | Search/filter/paginated payments with refund state |
| `/admin/payments/:reference` | Admin | Full payment detail, event timeline, ledger, notifications, refund state and audit trail |
| `/admin/refunds` | Admin | Read-only refund list (approval hidden; support-only) |
| `/admin/catalog` | Admin | Manage billers, services and input fields, including activation toggles |
| `/admin/fees` | Admin | Fee rules, agent commission and promotion window with audit reasons |
| `/admin/limits` | Admin | Daily/single-payment limits and fraud velocity rule with audit reasons |
| `/admin/audit` | Admin | Searchable/filterable/paginated audit log |
| `/admin/support/refunds` | Support | Support-only refund queue with confirmation dialog and approval action |
| `*` | Public | Not-found page |

## Architecture

```text
frontend/src/
├── app/          App routes and global providers (QueryClient, direction, router, auth)
├── components/
│   ├── common/   Brand, page header, loading/error/empty states, copyable reference
│   └── ui/       shadcn-style primitives (button, card, input, alert, sheet, ...)
├── features/
│   ├── auth/     customer sessionStorage session, AuthProvider, route guards, auth schemas
│   ├── admin/    separate admin session, AdminAuthProvider, role guards, toast provider
│   ├── billers/  catalog metadata, dynamic form schema, service payment flow
│   ├── payments/ status mapping, badges, inquiry summary, result, timeline, refund panel
│   └── wallet/   ledger helpers, transaction list, card top-up form
├── hooks/        idempotency key, debounce, copy-to-clipboard, countdown, document title
├── layouts/      responsive AppLayout/AuthLayout and AdminLayout (role-aware navigation)
├── lib/          env, cn, exact money helpers, API error normalization, formatting, i18n
├── pages/        customer route components and admin/ Admin Portal route components
├── routes/       customer and admin route path constants
├── services/     customer http client + typed services, isolated adminHttp + admin services
├── test/         test setup, Admin Portal tests and opt-in live integration test
└── types/        TypeScript mirrors of the backend API contracts
```

## Backend integration

All calls use the real FastAPI routes and the response shapes in `src/types/api.ts`.

| Frontend service | Backend endpoint | Used by |
| --- | --- | --- |
| `authService.issueToken` | `POST /auth/token` | Login, register auto-login |
| `authService.refreshToken` | `POST /auth/refresh` | Automatic token refresh near expiry |
| `accountsService.createCustomer` | `POST /accounts/customers` | Registration |
| `accountsService.getMe` | `GET /accounts/me` | Sidebar identity, blocked-account banner, dashboard |
| `walletService.getBalance` | `GET /wallet/balance` | Dashboard and wallet |
| `walletService.getTransactions` | `GET /wallet/transactions?limit&offset` | Dashboard and paginated wallet ledger |
| `walletService.cardTopUp` | `POST /wallet/top-ups/card` + `Idempotency-Key` | Card top-up form |
| `catalogService.getBillers` | `GET /catalog/billers` | Biller/services catalog, biller-name mapping |
| `paymentsService.inquire` | `POST /api/payments/inquiries` | Dynamic service form quote |
| `paymentsService.confirmPayment` | `POST /api/payments` + `Idempotency-Key` | Quote confirmation and safe retry |
| `paymentsService.getPayments` | `GET /api/payments?limit&offset` | Dashboard and payment history |
| `paymentsService.getPayment` | `GET /api/payments/{reference}` | Result card and details page |
| `paymentsService.getPaymentEvents` | `GET /api/payments/{reference}/events` | Event timeline |
| `paymentsService.requestRefund` | `POST /api/payments/{reference}/refund-requests` | Refund request panel |
| `adminAuthService.login` | `POST /auth/admin/token` | `/admin/login` |
| `adminAuthService.getProfile` | `GET /auth/admin/me` | Admin session validation |
| `adminAuthService.refreshToken` | `POST /auth/refresh` | Automatic admin token refresh |
| `adminService.getOverview` / `getDailyStats` | `GET /api/admin/overview`, `/api/admin/stats/daily` | Admin dashboard |
| `adminService.getCustomers` / `getAgents` / `createAgent` | `GET /api/admin/customers`, `GET /api/admin/agents`, `POST /accounts/agents` | Admin customer/agent pages |
| `adminService.blockAccount` / `unblockAccount` | `POST /accounts/{id}/block`, `/accounts/{id}/unblock` | Customer/agent management |
| `adminService.getPayments` / `getPaymentDetails` | `GET /api/admin/payments`, `/api/admin/payments/{reference}` | Admin payments/detail |
| `adminService.getRefunds` | `GET /api/admin/refunds` | Read-only admin refunds |
| `adminService.getSupportRefunds` / `approveRefund` | `GET /api/support/refunds`, `POST /api/support/payments/{reference}/refund-approval` | Support-only refund queue |
| `adminService.getAudit` | `GET /api/admin/audit` | Admin audit log |
| `adminService.getCatalog` / catalog mutations | `GET /api/admin/catalog/billers` + existing admin catalog routes | Admin catalog management |
| `adminService.getFees` / fee mutations | `/api/admin/fees*` | Fee & commission configuration |
| `adminService.getLimits` / limit mutations | `/api/admin/limits*` | Limits & fraud velocity configuration |

## Money, idempotency and uncertain outcomes

- **No floating point.** API decimal strings are parsed into `BigInt` cents in
  `src/lib/money.ts`; formatting, validation, min/max checks and ledger deltas stay exact.
  Inputs accept at most 12 integer digits and 2 decimal places, matching `NUMERIC(14,2)`.
- **Catalog-driven forms.** Required fields, validation patterns and amount rules come from
  the public catalog. Fixed-bill services never send `amount`; customer-priced services
  normalize the amount to two decimal places.
- **Idempotency keys.** `useIdempotencyKey` keeps a stable key for an unchanged payload
  (`crypto.randomUUID()` with a fallback), so retries of the same intent reuse the key while
  editing the payload creates a new intent. Keys are sent on card top-ups and payment
  confirmation.
- **Uncertain outcomes are never shown as failures.** Timeouts, network errors and 5xx
  responses are marked `isUncertain` in `normalizeApiError`. Payment confirmation then shows
  a warning that the payment may already exist, offers a safe status check that reuses the
  same idempotency key, and links to payment history instead of offering a new payment.
  Card top-ups similarly explain that the same details can be safely resubmitted and the
  wallet refreshed.
- **Backend payment statuses.** Every status (`Initiated`, `FundsHeld`, `SentToBiller`,
  `Completed`, `Failed`, `Unknown`, `Rejected`, `Refunded`) has a consistent label, tone and
  explanation in `src/features/payments/status.ts`. `Unknown` is non-terminal and explicit
  that funds remain held; pending payments poll while the details page is open.
- **Stale quotes.** A `409` on confirmation marks the quote stale and replaces the confirm
  button with “Request a fresh quote”.

## Auth and security

- Egyptian mobile + password sign-in and registration (`POST /auth/token`,
  `POST /accounts/customers`). Customer phone inputs are validated as exactly 11 digits
  using `^01[0125][0-9]{8}$` (prefixes `010`, `011`, `012`, `015`), with no trimming or
  truncation, and invalid input shows `Enter a valid Egyptian mobile number: 11 digits
  starting with 010, 011, 012, or 015.` The same rule/message is enforced on the
  backend. Passwords require 8-128 characters at registration; login accepts the
  existing password without trimming, wrong passwords show a clear error, and password
  fields have a show/hide toggle. Passwords are sent only to the backend, which stores
  only a salted PBKDF2-HMAC-SHA256 hash. No card credentials are stored. Simulated card
  tokens are sent directly to the backend and never persisted.
- The customer short-lived bearer session (`accessToken`, `accountId`, `role`,
  `expiresAt`) is stored in `sessionStorage` under `paylink.session.v1` with automatic
  renewal via `POST /auth/refresh` shortly before expiry. Closing the tab ends the
  session. Only `role === "customer"` is accepted; agent/support/admin roles are rejected
  at customer sign-in and cleared if found in customer storage.
- The Admin Portal uses a separate admin session storage key
  `paylink.admin.session.v1`, a separate Axios client (`adminHttp`), separate
  `AdminAuthProvider` and dedicated `/admin/*` route guards. Staff sign in only through
  `POST /auth/admin/token` with operator-provisioned accounts; there is no public admin
  registration. `role === "admin"` reaches admin pages; `role === "support"` is confined
  to `/admin/support/refunds`. Mismatched roles are redirected, and a customer session
  cannot enter `/admin` (nor an admin session enter customer pages).
- Customer protected routes redirect unauthenticated visitors to `/login` and restore
  their intended in-app path after sign-in; admin routes redirect to `/admin/login`.
- A `401` from a protected API clears the corresponding portal session, clears cached
  queries and redirects to that portal's login with a reason. `403` responses show the
  backend permission message. Tokens are never logged. Sensitive admin actions use
  confirmation dialogs and success/error toast notifications; unauthorized actions (for
  example refund approval for administrators) are hidden.
- Admin tokens cannot call support-only routes. Agent cash top-ups are agent-only on the
  backend, so the customer portal explains them instead of exposing an unusable form.

## Design, accessibility and RTL readiness

- Responsive fintech layout: dark desktop sidebar, mobile sheet navigation, cards and tables
  that collapse to mobile lists, consistent semantic status colors, skeleton loading,
  empty states, inline field errors and subtle fade transitions.
- Accessible forms use labels, `aria-invalid`, `aria-describedby` error/hint links,
  `aria-busy` on loading buttons and focus-visible rings. Messages use `role="alert"`.
- Layout uses logical CSS properties (`ps`/`pe`, `start`/`end`, `ms`/`me`) and RTL-aware
  icons. `DirectionProvider` supports `en`/`ltr` (default) and `ar`/`rtl` with `html`
  `lang`/`dir` switching, without translating strings yet.
- No fake statistics or sample transactions are rendered; every number and list comes from
  the backend (or an explicit empty state).

## Verification

Run from `frontend/`:

```bash
npm run typecheck
npm run lint
npm test
npm run build
npm run test:live   # requires the local backend stack
```

Last verified locally on 2026-12-20:

- `npm run typecheck`, `npm run lint`: pass with no errors or warnings.
- `npm test`: 84 tests passed, 8 skipped (live suite skipped by default) across 13 test
  files, including customer auth/schemas, money, API error normalization, session
  storage, route guards, idempotency keys, dynamic form schema, payment status mapping,
  inquiry summary details, Admin Portal session isolation, separate HTTP clients, admin
  login/refresh, role routing, dashboard stats, customer/agent/payment/refund/catalog/
  fee/limit/audit flows and support-only refund approval.
- `npm run build`: production build succeeds with vendor chunk splitting.
- `npm run test:live` was previously verified against the local stack (customer
  registration, token issue/refresh, wallet top-up, inquiries including ElectroCo/AquaCo
  customer details and invalid-meter errors, payment/refund flow). It was not rerun after
  the Admin Portal changes because the local Compose stack was not running and the new
  migrations (`0014`-`0016`) must not be applied automatically; run it against an
  explicitly migrated dev stack.
- Vite dev proxy is configured for `/auth`, `/accounts`, `/wallet`, `/catalog`, `/api`
  and `/health`.
- Tokens and passwords are never included in frontend logs.

## Backend gaps and deliberate decisions

These are documented rather than worked around by changing backend code:

1. **No CORS middleware.** Both portals default to same-origin API calls via the Vite
   proxy or a production reverse proxy. Cross-origin deployment requires a backend CORS
   change outside this frontend scope.
2. **No server-side logout/token revocation endpoint.** Sign-out clears the local session
   and query cache; the stateless bearer token remains valid until its short expiry.
3. **No customer refund-status endpoint.** Customers can submit one refund request on a
   completed payment; approval is a support action. Pending/accepted updates are visible
   through payment events and the refund submission receipt.
4. **Agent cash top-up is agent-only.** `POST /wallet/top-ups/agent` requires an agent
   role, so the customer portal shows guidance instead of the form.
5. **Payment history has no filters, total or biller/service names.** The UI uses offset
   pagination based on page size, and maps `biller_code` to biller names from the public
   catalog. Service names are only known during the payment flow.
6. **Catalog validation is enforced client-side.** `validation_pattern`, `min_amount` and
   `max_amount` are returned by the catalog and validated in the form; the backend inquiry
   still has final authority and its errors are shown.
7. **Card top-up idempotency keys are wallet-scoped across card and agent top-ups.** The
   frontend generates a unique key per user intent and changes it when the form payload
   changes.
8. **Customer verification upgrade** (`POST /accounts/me/verification-requests`) is not
   exposed because it was not part of the requested screen set; the sidebar shows the
   verification level returned by `/accounts/me`.
9. **Admin refunds are read-only by design.** Admin tokens cannot call support-only
   refund approval (`/api/support/*` returns `403` for admin). Only support staff, confined
   to `/admin/support/refunds`, see and use the approval action.
10. **No staff self-service registration or password reset UI.** Staff accounts are
    provisioned/reset only by an operator running `scripts/create_admin.py`; the Admin
    Portal login page intentionally has no registration form.

# Mock Biller Contracts

> **Implementation note (2026-12-18):** The ElectroCo, AquaCo and TopUpNet mock
> servers implement their inquiry/payment endpoints, normal/slow/refuse/silent modes,
> the `settlement_mismatch` control mode, the common reset control and the nightly
> `GET /settlements/latest` CSV endpoint. NetCo batch billing (US-37) remains an
> optional documented contract and is not implemented in `mock_billers/`. ElectroCo
> additionally exposes the additive load-test control endpoints documented in
> section 2.8.

## 1. Purpose and Conventions

This document defines the API contracts for the four PayLink mock billers. It is the single reference for implementing the mock servers and integrating them with PayLink.

All examples use fictional test data.

### 1.1 Biller Registry

| Biller | Code | Protocol | Port | Service |
|---|---|---|---:|---|
| ElectroCo | `ELECTROCO` | REST | 9001 | Electricity |
| AquaCo | `AQUACO` | SOAP | 9002 | Water |
| TopUpNet | `TOPUPNET` | REST | 9003 | Mobile top-up |
| NetCo | `NETCO` | BATCH_FILE | 9004 | Internet |

**Team decision:** Each mock server runs in a separate Docker container managed through Docker Compose.

### 1.2 Common Conventions

- Every payment request must contain a unique `paylink_reference`.
- The reference identifies the payment and is used for duplicate-request protection.
- Sending the same payment request again with the same `paylink_reference` must return the original result and must not create another payment.
- Repeating a request with the same reference must never return a duplicate-reference error.
- All v1 amounts are EGP decimal strings with exactly two decimal places, for example `"350.00"`.
- Amounts must never be sent as JSON floating-point numbers.
- ElectroCo v2 uses integer piasters as its specified exception.
- Timestamps use ISO 8601 UTC format.
- Normal response times follow each biller's behavior described below.

**Team decision:** Each mock generates a nightly settlement CSV with exactly these columns, in this order:

```csv
biller_reference,paylink_reference,amount,status,paid_at
ECO-5002,PL-E-1002,350.00,SUCCESS,2026-11-24T10:30:00Z
AQU-7002,PL-A-1002,240.00,SUCCESS,2026-11-24T10:40:00Z
```

**Team decision:** A settlement CSV includes the recorded result for each processed payment.

- `amount` is a decimal string with two decimal places.
- `paid_at` is an ISO 8601 UTC timestamp.
- `paid_at` is empty when no payment time exists.
- The settlement file is generated nightly and is available through the settlement endpoint described in each biller's section.

### 1.3 Common Control API

**Team decision:** Every mock exposes the following control endpoints.

#### Set a failure mode

`POST /control/mode`

Request example:

```json
{
  "mode": "slow",
  "value": 12000
}
```

Supported modes:

| Mode | Value | Behavior |
|---|---|---|
| `normal` | Omitted | Restore normal behavior |
| `slow` | `12000` | Delay the applicable response by 12 seconds. Not supported by NetCo |
| `refuse` | Error code or biller-specific value | Trigger the configured refusal |
| `silent` | Omitted | Accept the request but never send a response |
| `duplicate_callback` | `2` | Send the same callback twice; applicable to TopUpNet only |
| `settlement_mismatch` | Object containing `paylink_reference` and `status` | Put the specified payment in the settlement file with the supplied status, even if it differs from the recorded payment result |

**Team decision:** Example settlement mismatch configuration:

```json
{
  "mode": "settlement_mismatch",
  "value": {
    "paylink_reference": "PL-E-1002",
    "status": "SUCCESS"
  }
}
```

**Team decision:** The settlement mismatch mode changes the status written in the settlement CSV only. It does not change the mock's original payment response or stored payment result.

**Team decision:** A configured mode remains active until replaced or reset. Unsupported modes must return an error from the control endpoint.

#### Reset the mock

`POST /control/reset`

Request body: empty.

Example:

```bash
curl -X POST http://localhost:9001/control/reset
```

Reset disables all failure modes and restores normal behavior. For TopUpNet, it also restores the default callback delay.

---

## 2. ElectroCo

### 2.1 Behaviour

| Property | Value |
|---|---|
| Biller code | `ELECTROCO` |
| Service | Electricity |
| Protocol | REST |
| Port | 9001 |
| Customer identifier | Meter number |
| Normal response time | Under 1 second |
| Payment confirmation | Immediate |

ElectroCo identifies customers using their electricity meter number. It uses JSON request and response bodies over HTTP.

**Team decision:** The special meter number `00000012` makes ElectroCo answer the applicable inquiry or payment request after exactly 12 seconds, even when the `slow` mode is not enabled.

### 2.2 Inquiry

**Team decision:** Endpoint: `GET /v1/inquiries/{meter_number}`

Example request:

```bash
curl "http://localhost:9001/v1/inquiries/12345678?paylink_reference=PL-E-1001"
```

Successful response:

```json
{
  "paylink_reference": "PL-E-1001",
  "meter_number": "12345678",
  "customer_name": "Test Customer",
  "bill_amount": "350.00",
  "currency": "EGP",
  "status": "FOUND"
}
```

### 2.3 Payment

**Team decision:** Endpoint: `POST /v1/payments`

#### v1 request

```json
{
  "paylink_reference": "PL-E-1002",
  "meter_number": "12345678",
  "amount": "350.00"
}
```

#### v1 successful response

```json
{
  "paylink_reference": "PL-E-1002",
  "biller_reference": "ECO-5002",
  "amount": "350.00",
  "currency": "EGP",
  "status": "SUCCESS",
  "paid_at": "2026-11-24T10:30:00Z"
}
```

**Team decision:** Repeating a request with the same `paylink_reference` returns the original payment result.

### 2.4 ElectroCo API v2

ElectroCo v2 uses different field names, integer piasters, and a signature header.

**Team decision:** Proposed endpoint: `POST /v2/payments`.

#### v1 and v2 request comparison

| Field | v1 | v2 |
|---|---|---|
| Reference | `paylink_reference` | `client_reference` |
| Meter | `meter_number` | `meter_id` |
| Amount | `amount` as a decimal string, e.g. `"350.00"` | `amount_piasters` as an integer, e.g. `35000` |
| Signature | Not specified | `X-Signature` HTTP header |

#### v1 example

```json
{
  "paylink_reference": "PL-E-2001",
  "meter_number": "12345678",
  "amount": "350.00"
}
```

#### v2 example

```json
{
  "client_reference": "PL-E-2001",
  "meter_id": "12345678",
  "amount_piasters": 35000
}
```

**Team decision:** The v2 signature header uses a placeholder value for testing:

```bash
curl -X POST http://localhost:9001/v2/payments \
  -H "Content-Type: application/json" \
  -H "X-Signature: FAKE_SIGNATURE_FOR_TESTS" \
  -d '{"client_reference":"PL-E-2001","meter_id":"12345678","amount_piasters":35000}'
```

**Team decision:** The signature value is a test placeholder. The signing algorithm and key handling remain to be agreed.

### 2.5 Errors

**Team decision:** Proposed error codes:

| HTTP status | Error code | Meaning |
|---:|---|---|
| 404 | `METER_NOT_FOUND` | Meter number does not exist |
| 409 | `ALREADY_PAID` | Bill was already paid |
| 422 | `AMOUNT_MISMATCH` | Requested amount does not match the bill |
| 503 | `SERVICE_UNAVAILABLE` | ElectroCo cannot process the request |

Example error response:

```json
{
  "paylink_reference": "PL-E-1003",
  "error": {
    "code": "METER_NOT_FOUND",
    "message": "The supplied meter number was not found."
  }
}
```

### 2.6 Failure modes

**Team decision:** ElectroCo supports these failure modes:

| Mode | Exact trigger | Expected behavior | Reset |
|---|---|---|---|
| Slow | `{"mode":"slow","value":12000}` | Delays the inquiry or payment response by 12 seconds | `POST /control/reset` |
| Refuse | `{"mode":"refuse","value":"SERVICE_UNAVAILABLE"}` | Returns HTTP 503 with `SERVICE_UNAVAILABLE` | `POST /control/reset` |
| Silent | `{"mode":"silent"}` | Accepts the request but never sends a response | `POST /control/reset` |
| Settlement mismatch | `{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-E-1002","status":"SUCCESS"}}` | Writes the specified status into the settlement CSV for that reference | `POST /control/reset` |

**Team decision:** The special meter number `00000012` independently causes a 12-second response delay. It does not require a control mode.

### 2.7 Settlement File

**Team decision:** ElectroCo generates a nightly settlement CSV, available from:

`GET /settlements/latest`

The file uses the common settlement format defined in section 1.2. It lists each
recorded payment once; attempts with no payment time are `FAILED` with an empty
`paid_at`. An active `settlement_mismatch` mode overrides only the exported status
for its reference until the mode is replaced or reset.

### 2.8 Load-test control endpoints

These additive control endpoints let the NFR-2 k6 scenario register many unique
meters. They do not change the default meter `12345678`, the v1/v2 payment contracts
or the existing `/control/mode` and `/control/reset` behavior.

`POST /control/meters` adds a contiguous range of 8-digit meters:

```json
{
  "start": 20000000,
  "count": 6000,
  "customer_name": "k6 Load Test"
}
```

- `start` and `count` must be JSON integers, not strings or booleans.
- `1 <= count <= 100000`, `10000000 <= start <= 99999999`, and the last generated
  meter must not exceed `99999999`.
- `customer_name` is optional and defaults to `"Load Test Customer"`; blank values
  are rejected.
- Existing meters are left unchanged. The response reports how many new meters were
  added and the inclusive range:

```json
{"added": 6000, "start": "20000000", "end": "20005999"}
```

- Invalid payloads return `400` with error code `INVALID_CONTROL_METERS`.
- Added meters are found by both inquiry endpoints and can be paid once through v1 or
  v2, using the normal `350.00` EGP bill amount (`35000` piasters).

`POST /control/reset_state` clears recorded payment results, the paid-meter set and
any bulk-added meters, restoring only the default `12345678` customer. It does not
change the active failure mode. `POST /control/reset` remains responsible only for
resetting the failure mode.

---

## 3. AquaCo

### 3.1 Behaviour

| Property | Value |
|---|---|
| Biller code | `AQUACO` |
| Service | Water |
| Protocol | SOAP |
| Port | 9002 |
| Customer identifier | Water meter number |
| Normal response time | 2–4 seconds |
| Payment confirmation | Immediate response |

AquaCo uses XML requests and responses. Its field names and error codes differ from ElectroCo.

AquaCo rejects a payment when the requested amount is greater than the bill amount.

**Implementation note (duplicate bill guard):** A water meter can be paid once.
Repeating the same `PayLinkReference` returns the original result (idempotent retry);
a new `PayLinkReference` for an already-paid meter returns HTTP 409
`WATER_ALREADY_PAID`. This matches ElectroCo's paid-meter behaviour and prevents an
already-paid bill from being accepted as a second successful payment.

### 3.2 Inquiry

**Team decision:** Endpoint: `POST /soap/inquiry`

Request:

```xml
<InquiryRequest>
  <PayLinkReference>PL-A-1001</PayLinkReference>
  <WaterMeterNo>87654321</WaterMeterNo>
</InquiryRequest>
```

Successful response:

```xml
<InquiryResponse>
  <PayLinkReference>PL-A-1001</PayLinkReference>
  <WaterMeterNo>87654321</WaterMeterNo>
  <CustomerName>Test Customer</CustomerName>
  <BillAmount>240.00</BillAmount>
  <Currency>EGP</Currency>
  <Result>FOUND</Result>
</InquiryResponse>
```

### 3.3 Payment

**Team decision:** Endpoint: `POST /soap/payment`

Request:

```xml
<PaymentRequest>
  <PayLinkReference>PL-A-1002</PayLinkReference>
  <WaterMeterNo>87654321</WaterMeterNo>
  <PaidValue>240.00</PaidValue>
</PaymentRequest>
```

Successful response:

```xml
<PaymentResponse>
  <PayLinkReference>PL-A-1002</PayLinkReference>
  <BillerReference>AQU-7002</BillerReference>
  <PaidValue>240.00</PaidValue>
  <Currency>EGP</Currency>
  <Result>SUCCESS</Result>
  <PaidAt>2026-11-24T10:40:00Z</PaidAt>
</PaymentResponse>
```

**Team decision:** Repeating a request with the same `PayLinkReference` returns the original payment result.

### 3.4 Errors

**Team decision:** Proposed AquaCo-specific error codes:

| HTTP status | XML error code | Meaning |
|---|---|---|
| 404 | `WATER_METER_UNKNOWN` | Water meter does not exist |
| 422 | `WATER_AMOUNT_EXCEEDED` | Payment amount is greater than the bill amount |
| 409 | `WATER_ACCOUNT_BLOCKED` | Water account cannot accept payment |
| 409 | `WATER_ALREADY_PAID` | Water bill was already paid |
| 503 | `WATER_SYSTEM_ERROR` | AquaCo system error |

Example refusal response:

```xml
<PaymentResponse>
  <PayLinkReference>PL-A-1003</PayLinkReference>
  <Result>FAILED</Result>
  <ErrorCode>WATER_AMOUNT_EXCEEDED</ErrorCode>
  <Message>Paid value cannot exceed the bill amount.</Message>
</PaymentResponse>
```

### 3.5 Failure modes

**Team decision:** AquaCo supports these failure modes:

| Mode | Exact trigger | Expected behavior | Reset |
|---|---|---|---|
| Slow | `{"mode":"slow","value":12000}` | Delays the XML inquiry or payment response by 12 seconds | `POST /control/reset` |
| Refuse | `{"mode":"refuse","value":"WATER_AMOUNT_EXCEEDED"}` | Returns an XML refusal with `WATER_AMOUNT_EXCEEDED` | `POST /control/reset` |
| Silent | `{"mode":"silent"}` | Accepts the request but never sends a response | `POST /control/reset` |
| Settlement mismatch | `{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-A-1002","status":"FAILED"}}` | Writes the specified status into the settlement CSV for that reference | `POST /control/reset` |

### 3.6 Settlement File

**Team decision:** AquaCo generates a nightly settlement CSV, available from:

`GET /settlements/latest`

The file uses the common settlement format defined in section 1.2.

---

## 4. TopUpNet

### 4.1 Behaviour

| Property | Value |
|---|---|
| Biller code | `TOPUPNET` |
| Service | Mobile top-up |
| Protocol | REST |
| Port | 9003 |
| Customer identifier | Mobile phone number |
| Payment confirmation | Asynchronous callback |
| Default callback delay | 5 seconds in tests |

TopUpNet uses an asynchronous payment flow:

1. PayLink sends a recharge request.
2. TopUpNet immediately responds with `ACCEPTED`.
3. TopUpNet processes the recharge.
4. TopUpNet calls the supplied callback URL later.
5. The callback reports either `SUCCESS` or `FAILED`.

TopUpNet can send the same callback more than once.

### 4.2 Inquiry

TopUpNet does not provide a separate live inquiry in this proposed contract.

**Team decision:** The mobile number is validated as part of the recharge request. No inquiry endpoint is implemented.

### 4.3 Payment

**Team decision:** Endpoint: `POST /v1/recharges`

Request:

```json
{
  "paylink_reference": "PL-T-1001",
  "phone_number": "01000000001",
  "amount": "100.00",
  "currency": "EGP",
  "callback_url": "http://paylink:8000/api/callbacks/topupnet"
}
```

Initial response:

```json
{
  "paylink_reference": "PL-T-1001",
  "biller_reference": "TOP-8001",
  "status": "ACCEPTED",
  "message": "Recharge request accepted."
}
```

**Team decision:** Repeating a request with the same `paylink_reference` returns the original acceptance result and does not create another recharge.

#### Callback endpoint

**Team decision:** PayLink callback endpoint: `POST /api/callbacks/topupnet`.

Successful callback:

```json
{
  "paylink_reference": "PL-T-1001",
  "biller_reference": "TOP-8001",
  "status": "SUCCESS",
  "completed_at": "2026-11-24T11:00:05Z"
}
```

Failed callback:

```json
{
  "paylink_reference": "PL-T-1002",
  "biller_reference": "TOP-8002",
  "status": "FAILED",
  "error_code": "TOPUP_FAILED",
  "message": "The recharge could not be completed."
}
```

The mock may send the same callback more than once with the same reference and result.

### 4.4 Errors

**Team decision:** Proposed initial request error codes:

| HTTP status | Error code | Meaning |
|---|---|---|
| 400 | `INVALID_PHONE` | Invalid mobile number |
| 422 | `INVALID_AMOUNT` | Amount is not supported |
| 503 | `SERVICE_UNAVAILABLE` | TopUpNet cannot accept the request |

Sending the same `paylink_reference` again returns the original acceptance result. It is not an error.

Example error response:

```json
{
  "paylink_reference": "PL-T-1003",
  "error": {
    "code": "INVALID_PHONE",
    "message": "The supplied phone number is invalid."
  }
}
```

### 4.5 Failure modes

**Team decision:** TopUpNet supports these failure modes:

| Mode | Exact trigger | Expected behavior | Reset |
|---|---|---|---|
| Slow | `{"mode":"slow","value":12000}` | Delays the initial acceptance response by 12 seconds | `POST /control/reset` |
| Refuse | `{"mode":"refuse","value":"SERVICE_UNAVAILABLE"}` | Refuses the recharge request with `SERVICE_UNAVAILABLE` | `POST /control/reset` |
| Silent | `{"mode":"silent"}` | Accepts the recharge request but never sends a response | `POST /control/reset` |
| Duplicate callback | `{"mode":"duplicate_callback","value":2}` | Sends the same callback twice | `POST /control/reset` |
| Settlement mismatch | `{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-T-1001","status":"FAILED"}}` | Writes the specified status into the settlement CSV for that reference | `POST /control/reset` |

**Team decision:** The callback delay defaults to 5 seconds and can be configured by the mock implementation. Reset restores the default delay.

### 4.6 Settlement File

**Team decision:** TopUpNet generates a nightly settlement CSV, available from:

`GET /settlements/latest`

The file uses the common settlement format defined in section 1.2.

---

## 5. NetCo

### 5.1 Behaviour

| Property | Value |
|---|---|
| Biller code | `NETCO` |
| Service | Internet |
| Protocol | BATCH_FILE |
| Port | 9004 |
| Customer identifier | Internet account number |
| Live inquiry | Not available |
| Payment processing | One uploaded CSV per day |
| Result delivery | Next morning |

NetCo does not provide a live inquiry endpoint. PayLink uploads one CSV file per day containing payment requests. NetCo returns a result file the next morning.

### 5.2 Inquiry

NetCo does not support live inquiry.

**Team decision:** No inquiry endpoint is implemented. Account validation takes place during batch processing.

### 5.3 Payment

**Team decision:** Upload endpoint: `POST /batches`.

The request body is a CSV file with the following columns:

```csv
paylink_reference,account_number,amount
PL-N-1001,NET123456,300.00
PL-N-1002,NET654321,450.00
```

Example upload:

```bash
curl -X POST http://localhost:9004/batches \
  -H "Content-Type: text/csv" \
  --data-binary @netco-payments.csv
```

**Team decision:** Result endpoint: `GET /batches/{batch_id}/result`.

The result file uses the same five columns as the nightly settlement CSV:

```csv
biller_reference,paylink_reference,amount,status,paid_at
NET-9001,PL-N-1001,300.00,SUCCESS,2026-11-24T10:30:00Z
,PL-N-1002,450.00,FAILED,
```

A successful row contains a biller reference and payment timestamp. A failed row may have an empty biller reference and an empty `paid_at`.

**Team decision:** Repeating a batch payment with the same `paylink_reference` returns the original result and must not create another payment.

### 5.4 Errors

**Team decision:** Proposed error codes:

| Error code | Meaning |
|---|---|
| `INVALID_CSV` | Invalid CSV format or missing required columns |
| `ACCOUNT_NOT_FOUND` | Internet account does not exist |
| `INVALID_AMOUNT` | Invalid payment amount |

Sending a row with a `paylink_reference` that was already processed returns its original result. It is not a duplicate-reference error.

Example batch validation error:

```json
{
  "error": {
    "code": "INVALID_CSV",
    "message": "The CSV file is missing a required column."
  }
}
```

### 5.5 Failure modes

**Team decision:** NetCo supports batch-specific failure modes. It does not support `slow`, because processing and result delivery follow the daily batch schedule.

| Mode | Exact trigger | Expected behavior | Reset |
|---|---|---|---|
| Refuse | `{"mode":"refuse","value":{"account_number":"NET654321"}}` | Marks the row for the specified account number as `FAILED` in the result file | `POST /control/reset` |
| Silent | `{"mode":"silent"}` | Accepts the batch upload but never sends an HTTP response | `POST /control/reset` |
| Settlement mismatch | `{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-N-1001","status":"FAILED"}}` | Writes the specified status into the settlement CSV for that reference | `POST /control/reset` |

**Team decision:** The NetCo `refuse` mode requires an `account_number` in its value object. Other rows in the same batch are processed normally.

### 5.6 Settlement File

**Team decision:** NetCo generates a nightly settlement CSV, available from:

`GET /settlements/latest`

The file uses the common settlement format defined in section 1.2. NetCo batch
billing is an optional contract (US-37) and has no mock server implementation in
`mock_billers/`.

---

## 6. Failure Mode Summary

The following commands configure the failure modes. Reset each mock using its own `/control/reset` endpoint.

### 6.1 ElectroCo

**Slow**

```bash
curl -X POST http://localhost:9001/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"slow","value":12000}'
```

**Refuse**

```bash
curl -X POST http://localhost:9001/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"refuse","value":"SERVICE_UNAVAILABLE"}'
```

**Silent**

```bash
curl -X POST http://localhost:9001/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"silent"}'
```

**Settlement mismatch**

```bash
curl -X POST http://localhost:9001/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-E-1002","status":"SUCCESS"}}'
```

### 6.2 AquaCo

**Slow**

```bash
curl -X POST http://localhost:9002/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"slow","value":12000}'
```

**Refuse**

```bash
curl -X POST http://localhost:9002/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"refuse","value":"WATER_AMOUNT_EXCEEDED"}'
```

**Silent**

```bash
curl -X POST http://localhost:9002/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"silent"}'
```

**Settlement mismatch**

```bash
curl -X POST http://localhost:9002/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-A-1002","status":"FAILED"}}'
```

### 6.3 TopUpNet

**Slow**

```bash
curl -X POST http://localhost:9003/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"slow","value":12000}'
```

**Refuse**

```bash
curl -X POST http://localhost:9003/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"refuse","value":"SERVICE_UNAVAILABLE"}'
```

**Silent**

```bash
curl -X POST http://localhost:9003/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"silent"}'
```

**Duplicate callback**

```bash
curl -X POST http://localhost:9003/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"duplicate_callback","value":2}'
```

**Settlement mismatch**

```bash
curl -X POST http://localhost:9003/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-T-1001","status":"FAILED"}}'
```

### 6.4 NetCo

**Refuse a specific account**

```bash
curl -X POST http://localhost:9004/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"refuse","value":{"account_number":"NET654321"}}'
```

**Silent**

```bash
curl -X POST http://localhost:9004/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"silent"}'
```

**Settlement mismatch**

```bash
curl -X POST http://localhost:9004/control/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"settlement_mismatch","value":{"paylink_reference":"PL-N-1001","status":"FAILED"}}'
```

NetCo does not support slow mode.

### 6.5 Reset all mocks

```bash
curl -X POST http://localhost:9001/control/reset
curl -X POST http://localhost:9002/control/reset
curl -X POST http://localhost:9003/control/reset
curl -X POST http://localhost:9004/control/reset
```

---

## 7. Assumptions

- **Team decision:** Settlement files are generated nightly and exposed through `GET /settlements/latest`; the exact generation time and retention period remain to be agreed.
- **Team decision:** Settlement mismatch changes only the exported settlement status, not the mock's original payment result.
- **Team decision:** The ElectroCo v2 signature is represented by the `X-Signature` placeholder header until the signing details are agreed.
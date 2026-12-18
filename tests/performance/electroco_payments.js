// NFR-2 load scenario: 100 ElectroCo payments/s for 60 s (6,000 payments).
//
// Run against a dedicated Docker Compose stack after seeding:
//   k6 run tests/performance/electroco_payments.js
//
// Optional environment overrides:
//   BASE_URL=http://localhost:8000
//   ELECTROCO_URL=http://localhost:9001
//   PAYERS=1200               (5 payments per payer stays below the velocity limit)
//   METER_START=20000000
//   TOP_UP_AMOUNT=2000.00
//   RATE=100
//   DURATION=60s
//
// The setup stage resets ElectroCo's in-memory state, registers the bulk test
// meters through POST /control/meters, registers customers, tops up each wallet
// once, and obtains one bearer token per payer. Accounts use a timestamp-based
// phone prefix so repeated runs do not collide on the customer unique constraint.

import http from 'k6/http';
import { check, sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Rate, Trend } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const ELECTROCO_URL = __ENV.ELECTROCO_URL || 'http://localhost:9001';
const PAYERS = Number(__ENV.PAYERS || 1200);
const PAYMENTS_PER_PAYER = 5;
const TOTAL_PAYMENTS = PAYERS * PAYMENTS_PER_PAYER;
const METER_START = Number(__ENV.METER_START || 20000000);
const TOP_UP_AMOUNT = __ENV.TOP_UP_AMOUNT || '2000.00';
const RATE = Number(__ENV.RATE || 100);
const DURATION = __ENV.DURATION || '60s';
const PRE_VUS = Number(__ENV.PRE_VUS || Math.max(50, Math.ceil(RATE)));
const MAX_VUS = Number(__ENV.MAX_VUS || Math.max(100, Math.ceil(RATE * 2)));
const SERVICE_ID = __ENV.SERVICE_ID || 'electroco-prepaid';
const BATCH_SIZE = 50;

const flowDuration = new Trend('payment_flow_duration', true);
const loadErrorRate = new Rate('load_error_rate');
const paymentsCompleted = new Counter('payments_completed');

export const options = {
  scenarios: {
    electroco_payments: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: PRE_VUS,
      maxVUs: MAX_VUS,
      gracefulStop: '30s',
    },
  },
  thresholds: {
    'http_req_duration{step:inquiry}': ['p(95)<1500'],
    'http_req_duration{step:pay}': ['p(95)<1500'],
    payment_flow_duration: ['p(95)<1500'],
    load_error_rate: ['rate<0.01'],
    checks: ['rate>0.99'],
    payments_completed: ['count>=6000'],
  },
};

function headers(token) {
  const value = { 'Content-Type': 'application/json' };
  if (token) {
    value.Authorization = `Bearer ${token}`;
  }
  return value;
}

function assertBatch(responses, expectedStatus, label) {
  responses.forEach((response, index) => {
    if (response.status !== expectedStatus) {
      throw new Error(
        `${label} failed at index ${index}: status ${response.status} body ${response.body}`,
      );
    }
  });
}

function batchedRequests(path, items, method, expectedStatus, label) {
  for (let offset = 0; offset < items.length; offset += BATCH_SIZE) {
    const batch = items.slice(offset, offset + BATCH_SIZE).map((item) => ({
      method,
      url: `${BASE_URL}${path}`,
      body: item.body === undefined ? null : JSON.stringify(item.body),
      params: {
        headers: item.headers || headers(null),
        tags: { phase: 'setup' },
        timeout: '30s',
      },
    }));
    assertBatch(http.batch(batch), expectedStatus, label);
  }
}

export function setup() {
  const runSuffix = String(Date.now()).slice(-8);
  const phones = [];
  for (let i = 0; i < PAYERS; i += 1) {
    phones.push(`01${runSuffix}${String(i + 1).padStart(4, '0')}`);
  }

  // A dedicated load-test stack: clear prior mock state so meters are usable again.
  const resetMode = http.post(`${ELECTROCO_URL}/control/reset`, null, { tags: { phase: 'setup' } });
  if (resetMode.status !== 200) {
    throw new Error(`ElectroCo reset failed: ${resetMode.status} ${resetMode.body}`);
  }
  const resetState = http.post(`${ELECTROCO_URL}/control/reset_state`, null, {
    tags: { phase: 'setup' },
  });
  if (resetState.status !== 200) {
    throw new Error(`ElectroCo reset_state failed: ${resetState.status} ${resetState.body}`);
  }
  const meters = http.post(
    `${ELECTROCO_URL}/control/meters`,
    JSON.stringify({ start: METER_START, count: TOTAL_PAYMENTS, customer_name: 'k6 Load Test' }),
    {
      headers: headers(null),
      tags: { phase: 'setup' },
      timeout: '30s',
    },
  );
  if (meters.status !== 200) {
    throw new Error(`ElectroCo bulk meters failed: ${meters.status} ${meters.body}`);
  }

  batchedRequests(
    '/accounts/customers',
    phones.map((phone, index) => ({
      body: { phone_number: phone, display_name: `Load Payer ${index + 1}` },
    })),
    'POST',
    201,
    'customer registration',
  );

  const tokenResponses = [];
  for (let offset = 0; offset < phones.length; offset += BATCH_SIZE) {
    const batch = phones.slice(offset, offset + BATCH_SIZE).map((phone) => ({
      method: 'POST',
      url: `${BASE_URL}/auth/token`,
      body: JSON.stringify({ phone_number: phone }),
      params: { headers: headers(null), tags: { phase: 'setup' }, timeout: '30s' },
    }));
    const responses = http.batch(batch);
    assertBatch(responses, 200, 'token issuance');
    tokenResponses.push(...responses);
  }
  const tokens = tokenResponses.map((response) => JSON.parse(response.body).access_token);

  batchedRequests(
    '/wallet/top-ups/card',
    tokens.map((token, index) => ({
      body: { amount: TOP_UP_AMOUNT, card_token: 'ok-load-test-card' },
      headers: {
        ...headers(token),
        'Idempotency-Key': `load-topup-${runSuffix}-${index + 1}`,
      },
    })),
    'POST',
    201,
    'card top-up',
  );

  const jobs = [];
  for (let payer = 0; payer < PAYERS; payer += 1) {
    for (let payment = 0; payment < PAYMENTS_PER_PAYER; payment += 1) {
      const meter = String(METER_START + payer * PAYMENTS_PER_PAYER + payment).padStart(8, '0');
      jobs.push({ token: tokens[payer], meter });
    }
  }
  return { jobs, runSuffix };
}

export default function (data) {
  const iterationIndex = exec.scenario.iterationInTest;
  const job = data.jobs[iterationIndex % data.jobs.length];
  const startedAt = Date.now();

  const inquiry = http.post(
    `${BASE_URL}/api/payments/inquiries`,
    JSON.stringify({
      service_id: SERVICE_ID,
      fields: { meter_number: job.meter },
    }),
    {
      headers: headers(job.token),
      tags: { step: 'inquiry' },
      timeout: '15s',
    },
  );
  const inquiryOk = check(inquiry, {
    'inquiry status is 201': (response) => response.status === 201,
  });
  if (!inquiryOk) {
    loadErrorRate.add(1);
    return;
  }
  const inquiryReference = JSON.parse(inquiry.body).reference;

  const payment = http.post(
    `${BASE_URL}/api/payments`,
    JSON.stringify({ inquiry_reference: inquiryReference }),
    {
      headers: {
        ...headers(job.token),
        'Idempotency-Key': `load-pay-${job.meter}-${data.runSuffix}`,
      },
      tags: { step: 'pay' },
      timeout: '15s',
    },
  );
  const paymentOk = check(payment, {
    'payment status is 200': (response) => response.status === 200,
    'payment completed': (response) => {
      if (response.status !== 200) {
        return false;
      }
      try {
        return JSON.parse(response.body).status === 'Completed';
      } catch (_error) {
        return false;
      }
    },
  });

  flowDuration.add(Date.now() - startedAt);
  loadErrorRate.add(paymentOk ? 0 : 1);
  if (paymentOk) {
    paymentsCompleted.add(1);
  }
  sleep(0);
}

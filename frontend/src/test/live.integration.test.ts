// @vitest-environment node
/**
 * Opt-in live integration check against a running PayLink stack.
 *
 * Run with `PAYLINK_LIVE_TEST=1 PAYLINK_LIVE_API_URL=http://localhost:8000 npm run test:live`.
 * It uses the same Axios service layer and endpoints as the browser app. The test creates
 * a unique customer and payments in the target environment, so only run it against a
 * development/test stack.
 */
import { beforeAll, describe, expect, it } from 'vitest';
import { createIdempotencyKey } from '@/hooks/useIdempotencyKey';
import { normalizeApiError } from '@/lib/apiError';
import { accountsService } from '@/services/accounts';
import { authService } from '@/services/auth';
import { catalogService } from '@/services/catalog';
import { configureHttpAuth, http } from '@/services/http';
import { paymentsService } from '@/services/payments';
import { walletService } from '@/services/wallet';

const liveEnv =
  (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env ?? {};
const LIVE = liveEnv.PAYLINK_LIVE_TEST === '1';
const API_URL = liveEnv.PAYLINK_LIVE_API_URL ?? 'http://localhost:8000';
const ELECTROCO_URL = liveEnv.PAYLINK_LIVE_ELECTROCO_URL ?? 'http://localhost:9001';

describe.skipIf(!LIVE)('live PayLink backend integration', () => {
  const suffix = String(Date.now()).slice(-8);
  const password = 'CorrectHorse1!';
  const phone = `010${suffix}`;
  const zeroBalancePhone = `011${suffix}`;
  let accessToken = '';
  let accountId = '';
  let secondAccessToken = '';

  async function addMeter(): Promise<string> {
    const start = 10_000_000 + (Date.now() % 80_000_000);
    const response = await fetch(`${ELECTROCO_URL}/control/meters`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start, count: 1, customer_name: 'Frontend Live Check' }),
    });
    expect(response.ok).toBe(true);
    const body = (await response.json()) as { added: number; start: string };
    expect(body.added).toBeGreaterThan(0);
    return body.start;
  }

  beforeAll(() => {
    http.defaults.baseURL = API_URL;
  });

  it('registers a customer, issues and refreshes a customer token', async () => {
    const created = await accountsService.createCustomer({
      phone_number: phone,
      password,
      display_name: 'Frontend Live Check',
    });
    expect(created.kind).toBe('CUSTOMER');
    expect(created.phone_number).toBe(phone);
    accountId = created.id;

    const token = await authService.issueToken({ phone_number: phone, password });
    expect(token.role).toBe('customer');
    expect(token.account_id).toBe(accountId);
    expect(token.expires_in).toBeGreaterThan(0);
    accessToken = token.access_token;

    configureHttpAuth(() => accessToken);
    const refreshed = await authService.refreshToken();
    expect(refreshed.role).toBe('customer');
    expect(refreshed.account_id).toBe(accountId);
    accessToken = refreshed.access_token;

    const me = await accountsService.getMe();
    expect(me.id).toBe(accountId);
    expect(me.status).toBe('ACTIVE');
  });

  it('reads the wallet balance and performs an idempotent card top-up', async () => {
    const balance = await walletService.getBalance();
    expect(balance).toEqual({ available: '0.00', held: '0.00', currency: 'EGP' });

    const key = createIdempotencyKey();
    const first = await walletService.cardTopUp(
      { amount: '1000.00', card_token: 'ok_live_check' },
      key,
    );
    expect(first.status).toBe('COMPLETED');
    expect(first.amount).toBe('1000.00');
    expect(first.reference.length).toBeGreaterThan(0);

    const replay = await walletService.cardTopUp(
      { amount: '1000.00', card_token: 'ok_live_check' },
      key,
    );
    expect(replay.id).toBe(first.id);
    expect(replay.reference).toBe(first.reference);

    const afterTopUp = await walletService.getBalance();
    expect(afterTopUp.available).toBe('1000.00');

    const txPage = await walletService.getTransactions(10, 0);
    expect(txPage.total).toBeGreaterThanOrEqual(1);
    expect(txPage.items.some((item) => item.type === 'TOP_UP' && item.reference === first.reference)).toBe(true);
  });

  it('maps a declined card top-up to a definite 402 error without changing balance', async () => {
    let caught: unknown;
    try {
      await walletService.cardTopUp(
        { amount: '25.00', card_token: 'declined_live_check' },
        createIdempotencyKey(),
      );
    } catch (error) {
      caught = error;
    }
    const normalized = normalizeApiError(caught);
    expect(normalized.status).toBe(402);
    expect(normalized.isUncertain).toBe(false);

    const balance = await walletService.getBalance();
    expect(balance.available).toBe('1000.00');
  });

  it('loads the real catalog and follows the dynamic inquiry → confirm → status flow', async () => {
    const billers = await catalogService.getBillers();
    const codes = billers.map((biller) => biller.code);
    expect(codes).toEqual(expect.arrayContaining(['ELECTROCO', 'TOPUPNET']));

    const topUpNet = billers.find((biller) => biller.code === 'TOPUPNET');
    const mobile = topUpNet?.services.find((service) => service.public_id === 'topupnet-mobile');
    expect(mobile?.customer_sets_amount).toBe(true);

    const mobileQuote = await paymentsService.inquire({
      service_id: 'topupnet-mobile',
      fields: { phone_number: phone },
      amount: '50.00',
    });
    expect(mobileQuote.amount).toBe('50.00');
    expect(mobileQuote.fee).toMatch(/^\d+\.\d{2}$/);
    expect(mobileQuote.total).toMatch(/^\d+\.\d{2}$/);

    const meter = await addMeter();
    const inquiry = await paymentsService.inquire({
      service_id: 'electroco-prepaid',
      fields: { meter_number: meter },
    });
    expect(inquiry.amount).toBe('350.00');
    expect(inquiry.fee).toBe('2.50');
    expect(inquiry.total).toBe('352.50');
    expect(inquiry.customer_name).toBe('Frontend Live Check');
    expect(inquiry.currency).toBe('EGP');

    const confirmKey = createIdempotencyKey();
    const payment = await paymentsService.confirmPayment(inquiry.reference, confirmKey);
    expect(payment.status).toBe('Completed');
    expect(payment.amount).toBe('350.00');
    expect(payment.fee).toBe('2.50');
    expect(payment.total).toBe('352.50');
    expect(payment.biller_code).toBe('ELECTROCO');

    const replay = await paymentsService.confirmPayment(inquiry.reference, confirmKey);
    expect(replay.reference).toBe(payment.reference);
    expect(replay.status).toBe('Completed');

    const detail = await paymentsService.getPayment(payment.reference);
    expect(detail.reference).toBe(payment.reference);
    expect(detail.status).toBe('Completed');

    const events = await paymentsService.getPaymentEvents(payment.reference, 100, 0);
    expect(events.length).toBeGreaterThan(0);
    expect(events.some((event) => event.kind === 'STATUS_CHANGE')).toBe(true);
    expect(events.some((event) => event.to_status === 'Completed')).toBe(true);

    const history = await paymentsService.getPayments(20, 0);
    expect(history.some((item) => item.reference === payment.reference)).toBe(true);

    const refund = await paymentsService.requestRefund(payment.reference, 'live frontend check');
    expect(refund.reference).toBe(payment.reference);
    expect(refund.approved_at).toBeNull();
    expect(refund.reason).toBe('live frontend check');

    const eventsAfterRefund = await paymentsService.getPaymentEvents(payment.reference, 100, 0);
    expect(eventsAfterRefund.some((event) => event.kind === 'REFUND_REQUESTED')).toBe(true);

    const balance = await walletService.getBalance();
    expect(balance.available).toBe('647.50');
    expect(balance.held).toBe('0.00');
  });

  it('returns a Rejected payment snapshot (HTTP 200) when the wallet has insufficient funds', async () => {
    const created = await accountsService.createCustomer({
      phone_number: zeroBalancePhone,
      password,
      display_name: 'Frontend Live Zero',
    });
    expect(created.status).toBe('ACTIVE');
    const token = await authService.issueToken({
      phone_number: zeroBalancePhone,
      password,
    });
    secondAccessToken = token.access_token;
    configureHttpAuth(() => secondAccessToken);

    const meter = await addMeter();
    const inquiry = await paymentsService.inquire({
      service_id: 'electroco-prepaid',
      fields: { meter_number: meter },
    });
    const payment = await paymentsService.confirmPayment(
      inquiry.reference,
      createIdempotencyKey(),
    );
    expect(payment.status).toBe('Rejected');
    expect(payment.reason).toBeTruthy();

    const balance = await walletService.getBalance();
    expect(balance.available).toBe('0.00');
    expect(balance.held).toBe('0.00');
  });

  it('rejects incorrect passwords and unknown phone numbers with the same 401 error', async () => {
    for (const payload of [
      { phone_number: '01299999999', password },
      { phone_number: phone, password: 'WrongPassword1!' },
    ]) {
      let caught: unknown;
      try {
        await authService.issueToken(payload);
      } catch (error) {
        caught = error;
      }
      const normalized = normalizeApiError(caught);
      expect(normalized.status).toBe(401);
      expect(normalized.message).toBe('invalid credentials');
      expect(normalized.isUncertain).toBe(false);
    }
  });

  it('rejects invalid phone numbers before issuing a session', async () => {
    for (const invalidPhone of ['0100000ABCD', '0100 0000001', '0100000000+']) {
      let caught: unknown;
      try {
        await authService.issueToken({ phone_number: invalidPhone, password });
      } catch (error) {
        caught = error;
      }
      const normalized = normalizeApiError(caught);
      expect(normalized.status).toBe(422);
      expect(normalized.isUncertain).toBe(false);
    }

    let registrationError: unknown;
    try {
      await accountsService.createCustomer({
        phone_number: '0100-000001',
        password,
        display_name: 'Invalid Phone',
      });
    } catch (error) {
      registrationError = error;
    }
    expect(normalizeApiError(registrationError).status).toBe(422);
  });

  it('returns real bill amounts for every supported ElectroCo and AquaCo meter', async () => {
    const electroco = await paymentsService.inquire({
      service_id: 'electroco-prepaid',
      fields: { meter_number: '12345678' },
    });
    expect(electroco.amount).toBe('350.00');
    expect(electroco.fee).toBe('2.50');
    expect(electroco.total).toBe('352.50');
    expect(electroco.customer_name).toBe('Test Customer');
    expect(electroco.currency).toBe('EGP');

    const aquaco = await paymentsService.inquire({
      service_id: 'aquaco-water',
      fields: { meter_number: '87654321' },
    });
    expect(aquaco.amount).toBe('240.00');
    expect(aquaco.fee).toBe('2.50');
    expect(aquaco.total).toBe('242.50');
    expect(aquaco.customer_name).toBe('Test Customer');
    expect(aquaco.currency).toBe('EGP');

    for (const [serviceId, meter, message] of [
      ['electroco-prepaid', '99999999', 'The electricity meter number does not exist or is not registered.'],
      ['aquaco-water', '11111111', 'The water meter number does not exist.'],
    ] as const) {
      let caught: unknown;
      try {
        await paymentsService.inquire({
          service_id: serviceId,
          fields: { meter_number: meter },
        });
      } catch (error) {
        caught = error;
      }
      const normalized = normalizeApiError(caught);
      expect(normalized.status).toBe(422);
      expect(normalized.message).toBe(message);
    }
  }, 20_000);
});

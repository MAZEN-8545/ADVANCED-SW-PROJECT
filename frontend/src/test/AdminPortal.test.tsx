import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AxiosError, type AxiosResponse } from 'axios';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/app/App';
import { AuthProvider } from '@/features/auth/AuthProvider';
import { writeSession } from '@/features/auth/session';
import { EGYPTIAN_MOBILE_MESSAGE } from '@/features/auth/schemas';
import { AdminAuthProvider } from '@/features/admin/AdminAuthProvider';
import { writeAdminSession } from '@/features/admin/session';
import { AdminToastProvider } from '@/features/admin/AdminToastProvider';
import { adminAuthService } from '@/services/adminAuth';
import { adminService } from '@/services/admin';
import { authService } from '@/services/auth';
import type {
  AdminAgent,
  AdminAuditItem,
  AdminCatalogResponse,
  AdminCustomer,
  AdminOverview,
  AdminPaymentDetail,
  AdminPaymentItem,
  AdminRefundItem,
  AdminTokenResponse,
  DailyTotals,
  FeesRules,
  AdminLimitsResponse,
} from '@/types/api';

vi.mock('@/services/admin', () => ({
  adminService: {
    getProfile: vi.fn(),
    getOverview: vi.fn(),
    getDailyStats: vi.fn(),
    getCustomers: vi.fn(),
    getAgents: vi.fn(),
    createAgent: vi.fn(),
    blockAccount: vi.fn(),
    unblockAccount: vi.fn(),
    getPayments: vi.fn(),
    getPaymentDetails: vi.fn(),
    getRefunds: vi.fn(),
    getSupportRefunds: vi.fn(),
    approveRefund: vi.fn(),
    getAudit: vi.fn(),
    getCatalog: vi.fn(),
    createBiller: vi.fn(),
    updateBiller: vi.fn(),
    setBillerActive: vi.fn(),
    createService: vi.fn(),
    updateService: vi.fn(),
    setServiceActive: vi.fn(),
    addInputField: vi.fn(),
    updateInputField: vi.fn(),
    removeInputField: vi.fn(),
    getFees: vi.fn(),
    updateFeeRule: vi.fn(),
    updateCommission: vi.fn(),
    updatePromotion: vi.fn(),
    getLimits: vi.fn(),
    updateDailyLimit: vi.fn(),
    updateSinglePaymentLimits: vi.fn(),
    updateVelocity: vi.fn(),
  },
}));

vi.mock('@/services/adminAuth', () => ({
  adminAuthService: {
    login: vi.fn(),
    refreshToken: vi.fn(),
    getProfile: vi.fn(),
  },
}));

vi.mock('@/services/auth', () => ({
  authService: {
    issueToken: vi.fn(),
    refreshToken: vi.fn(),
  },
}));

const adminToken: AdminTokenResponse = {
  access_token: 'admin-token',
  token_type: 'bearer',
  expires_in: 900,
  role: 'admin',
  account_id: 'staff-1',
  username: 'ops.admin',
  display_name: 'Ops Admin',
};

const supportToken: AdminTokenResponse = {
  ...adminToken,
  access_token: 'support-token',
  role: 'support',
  account_id: 'staff-2',
  username: 'support.queue',
  display_name: 'Support Agent',
};

const overviewFixture: AdminOverview = {
  total_customers: 12,
  total_agents: 3,
  total_payments: 40,
  successful_payments: 25,
  failed_payments: 5,
  refunded_payments: 4,
  pending_payments: 6,
  refunds_pending: 1,
  refunds_approved: 2,
  total_transaction_value: '12345.50',
  fees_earned: '123.45',
  commissions_paid: '49.38',
};

const dailyFixture: DailyTotals[] = [
  {
    day: '2026-12-20',
    timezone: 'Africa/Cairo',
    currency: 'EGP',
    payments_count: 4,
    payments_value: '1000.00',
    fees_earned: '10.00',
    commissions_paid: '4.00',
    failures_by_biller: [{ biller_code: 'electroco', count: 1 }],
  },
];

const customerFixture: AdminCustomer = {
  id: '11111111-1111-1111-1111-111111111111',
  kind: 'CUSTOMER',
  display_name: 'Mona Hassan',
  phone_number: '01012345678',
  email: 'mona@example.com',
  status: 'ACTIVE',
  block_reason: null,
  blocked_until: null,
  verification_level: 'BASIC',
  wallet_available: '500.00',
  wallet_held: '25.00',
};

const agentFixture: AdminAgent = {
  id: '22222222-2222-2222-2222-222222222222',
  kind: 'AGENT',
  display_name: 'Karim Shop',
  phone_number: '01112345678',
  email: null,
  status: 'ACTIVE',
  block_reason: null,
  blocked_until: null,
  verification_level: null,
  wallet_available: '1000.00',
  wallet_held: '0.00',
  terminal_code: 'TERM-01',
  shop_name: 'Karim Market',
  shop_address: 'Cairo',
};

const paymentFixture: AdminPaymentItem = {
  reference: '33333333-3333-3333-3333-333333333333',
  inquiry_reference: '44444444-4444-4444-4444-444444444444',
  biller_code: 'electroco',
  biller_reference: 'BILL-123',
  amount: '350.00',
  fee: '2.50',
  total: '352.50',
  status: 'Completed',
  reason: null,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T10:01:00Z',
  query_attempts: 0,
  next_query_at: null,
  payer_id: customerFixture.id,
  payer_name: customerFixture.display_name,
  payer_phone: customerFixture.phone_number,
  refund_requested: true,
  refund_approved: false,
};

const refundFixture: AdminRefundItem = {
  reference: paymentFixture.reference,
  reason: 'Duplicate payment',
  requested_at: '2026-12-20T11:00:00Z',
  approved_at: null,
  approved_by: null,
  refunded_amount: null,
  payment_total: '352.50',
  payment_status: 'Completed',
  biller_code: 'electroco',
  payer_id: customerFixture.id,
  payer_name: customerFixture.display_name,
  payer_phone: customerFixture.phone_number,
};

const auditFixture: AdminAuditItem = {
  id: 1,
  occurred_at: '2026-12-20T11:05:00Z',
  actor_id: 'staff-2',
  actor_role: 'support',
  action: 'REFUND_APPROVED',
  reason: 'Duplicate payment',
  object_type: 'payment',
  object_id: paymentFixture.reference,
  details: { amount: '352.50' },
};

const catalogFixture: AdminCatalogResponse = {
  billers: [
    {
      code: 'electroco',
      name: 'ElectroCo',
      category: 'ELECTRICITY',
      integration_style: 'REST_SYNC',
      active: true,
      services: [
        {
          public_id: 'electricity',
          name: 'Electricity bill',
          identifier_field: 'meter_number',
          min_amount: '5.00',
          max_amount: '10000.00',
          customer_sets_amount: false,
          active: true,
          input_fields: [
            {
              id: '55555555-5555-5555-5555-555555555555',
              name: 'meter_number',
              label: 'Meter number',
              display_order: 1,
              is_required: true,
              validation_pattern: '^[0-9]{8}$',
            },
          ],
        },
      ],
    },
  ],
};

const feesFixture: FeesRules = {
  fees: {
    electricity: { type: 'fixed', amount: '2.50' },
    mobile_topup: {
      type: 'percentage',
      rate: '0.015',
      minimum: '1.00',
      rounding: 'ROUND_HALF_UP',
    },
  },
  promotion: { biller: null, start_date: null, end_date: null },
  commission: { agent_share_of_fee: '0.40' },
};

const limitsFixture: AdminLimitsResponse = {
  timezone: 'Africa/Cairo',
  limits: {
    daily_payment_limit: { basic: '5000.00', verified: '30000.00' },
    single_payment: { min: '5.00', max: '10000.00' },
  },
  velocity: { max_payments: 5, window_seconds: 60, block_minutes: 10 },
};

const paymentDetailFixture: AdminPaymentDetail = {
  payment: {
    reference: paymentFixture.reference,
    inquiry_reference: paymentFixture.inquiry_reference,
    biller_code: paymentFixture.biller_code,
    biller_reference: paymentFixture.biller_reference,
    amount: paymentFixture.amount,
    fee: paymentFixture.fee,
    total: paymentFixture.total,
    status: paymentFixture.status,
    reason: paymentFixture.reason,
    created_at: paymentFixture.created_at,
    updated_at: paymentFixture.updated_at,
    query_attempts: paymentFixture.query_attempts,
    next_query_at: paymentFixture.next_query_at,
  },
  payer_id: customerFixture.id,
  payer_name: customerFixture.display_name,
  payer_phone: customerFixture.phone_number,
  events: [],
  ledger_entries: [],
  notifications: [],
  refund: null,
  audit: [],
};

function seedAdminSession(role: 'admin' | 'support' = 'admin') {
  writeAdminSession({
    accessToken: role === 'admin' ? 'admin-token' : 'support-token',
    accountId: role === 'admin' ? 'staff-1' : 'staff-2',
    username: role === 'admin' ? 'ops.admin' : 'support.queue',
    displayName: role === 'admin' ? 'Ops Admin' : 'Support Agent',
    role,
    expiresAt: Date.now() + 10 * 60_000,
  });
}

function seedCustomerSession() {
  writeSession({
    accessToken: 'customer-token',
    accountId: customerFixture.id,
    role: 'customer',
    expiresAt: Date.now() + 10 * 60_000,
  });
}

function renderApp(initialPath: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AuthProvider>
          <AdminToastProvider>
            <AdminAuthProvider>
              <App />
            </AdminAuthProvider>
          </AdminToastProvider>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function unauthorizedError(): AxiosError {
  return new AxiosError(
    'Request failed with status code 401',
    'ERR_BAD_REQUEST',
    undefined,
    undefined,
    {
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config: {},
      data: { detail: 'invalid credentials' },
    } as AxiosResponse,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(adminAuthService.refreshToken).mockResolvedValue({
    access_token: 'refreshed',
    token_type: 'bearer',
    expires_in: 900,
    role: 'admin',
    account_id: 'staff-1',
  });
  vi.mocked(authService.refreshToken).mockResolvedValue({
    access_token: 'refreshed',
    token_type: 'bearer',
    expires_in: 900,
    role: 'customer',
    account_id: customerFixture.id,
  });
  vi.mocked(adminService.getOverview).mockResolvedValue(overviewFixture);
  vi.mocked(adminService.getDailyStats).mockResolvedValue(dailyFixture);
  vi.mocked(adminService.getCustomers).mockResolvedValue({
    items: [customerFixture],
    total: 45,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminService.getAgents).mockResolvedValue({
    items: [agentFixture],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminService.getPayments).mockResolvedValue({
    items: [paymentFixture],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminService.getPaymentDetails).mockResolvedValue(paymentDetailFixture);
  vi.mocked(adminService.getRefunds).mockResolvedValue({
    items: [refundFixture],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminService.getSupportRefunds).mockResolvedValue({
    items: [refundFixture],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminService.getAudit).mockResolvedValue({
    items: [auditFixture],
    total: 30,
    limit: 25,
    offset: 0,
  });
  vi.mocked(adminService.getCatalog).mockResolvedValue(catalogFixture);
  vi.mocked(adminService.getFees).mockResolvedValue(feesFixture);
  vi.mocked(adminService.getLimits).mockResolvedValue(limitsFixture);
});

describe('Admin Portal authentication and session isolation', () => {
  it('redirects unauthenticated visitors to the dedicated admin login', () => {
    renderApp('/admin');
    expect(screen.getByText('Admin Portal sign in')).toBeInTheDocument();
    expect(adminService.getOverview).not.toHaveBeenCalled();
  });

  it('does not allow a customer session to enter the Admin Portal', async () => {
    seedCustomerSession();
    renderApp('/admin');
    expect(await screen.findByText('Admin Portal sign in')).toBeInTheDocument();
    expect(adminService.getOverview).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem('paylink.session.v1')).not.toBeNull();
  });

  it('does not allow an admin session to enter the customer portal', async () => {
    seedAdminSession('admin');
    renderApp('/wallet');
    expect(await screen.findByText(/sign in securely/i)).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.admin.session.v1')).not.toBeNull();
  });

  it('signs in through /auth/admin/token, stores a separate admin session and opens the dashboard', async () => {
    vi.mocked(adminAuthService.login).mockResolvedValue(adminToken);
    const user = userEvent.setup();
    renderApp('/admin/login');

    await user.type(screen.getByLabelText('Username'), 'ops.admin');
    const password = screen.getByLabelText('Password');
    await user.type(password, 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: 'Show password' }));
    expect(password).toHaveAttribute('type', 'text');
    await user.click(screen.getByRole('button', { name: /sign in to admin portal/i }));

    await waitFor(() => {
      expect(adminAuthService.login).toHaveBeenCalledWith({
        username: 'ops.admin',
        password: 'CorrectHorse1!',
      });
    });
    expect(await screen.findByText('Operations dashboard')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.admin.session.v1')).toContain('admin-token');
    expect(window.sessionStorage.getItem('paylink.session.v1')).toBeNull();
    expect(screen.getByRole('link', { name: 'Customers' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Refund queue' })).not.toBeInTheDocument();
  });

  it('shows a clear error for wrong admin credentials and stores no session', async () => {
    vi.mocked(adminAuthService.login).mockRejectedValue(unauthorizedError());
    const user = userEvent.setup();
    renderApp('/admin/login');

    await user.type(screen.getByLabelText('Username'), 'ops.admin');
    await user.type(screen.getByLabelText('Password'), 'WrongPassword1!');
    await user.click(screen.getByRole('button', { name: /sign in to admin portal/i }));

    expect(
      await screen.findByText(
        'Incorrect username or password. Check your staff credentials and try again.',
      ),
    ).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.admin.session.v1')).toBeNull();
  });

  it('routes support staff to the support refund queue and hides admin sections', async () => {
    vi.mocked(adminAuthService.login).mockResolvedValue(supportToken);
    const user = userEvent.setup();
    renderApp('/admin/login');

    await user.type(screen.getByLabelText('Username'), 'support.queue');
    await user.type(screen.getByLabelText('Password'), 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: /sign in to admin portal/i }));

    expect(await screen.findByText('Support refund queue')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Customers' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Refund queue' })).toBeInTheDocument();
    expect(
      (await screen.findAllByRole('button', { name: 'Approve refund' })).length,
    ).toBeGreaterThan(0);
  });

  it('prevents support staff from visiting admin-only routes', async () => {
    seedAdminSession('support');
    renderApp('/admin/customers');
    expect(await screen.findByText('Support refund queue')).toBeInTheDocument();
    expect(adminService.getCustomers).not.toHaveBeenCalled();
  });

  it('prevents admins from visiting the support-only refund queue', async () => {
    seedAdminSession('admin');
    renderApp('/admin/support/refunds');
    expect(await screen.findByText('Operations dashboard')).toBeInTheDocument();
    expect(adminService.getSupportRefunds).not.toHaveBeenCalled();
  });
});

describe('Admin Portal data pages', () => {
  it('shows database-backed totals and daily stats on the dashboard', async () => {
    seedAdminSession('admin');
    renderApp('/admin');

    expect(await screen.findByText('Total transaction value')).toBeInTheDocument();
    expect(screen.getByText('EGP 12,345.50')).toBeInTheDocument();
    expect(screen.getByText('EGP 123.45')).toBeInTheDocument();
    expect(screen.getByText('EGP 49.38')).toBeInTheDocument();
    expect((await screen.findAllByText('electroco: 1')).length).toBeGreaterThan(0);
    expect(adminService.getOverview).toHaveBeenCalledTimes(1);
    expect(adminService.getDailyStats).toHaveBeenCalledWith(7);
  });

  it('searches, paginates and confirms blocking a customer', async () => {
    vi.mocked(adminService.blockAccount).mockResolvedValue({
      id: customerFixture.id,
      status: 'BLOCKED',
      block_reason: 'Suspicious activity review',
      blocked_until: null,
    });
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/customers');

    expect((await screen.findAllByText('Mona Hassan')).length).toBeGreaterThan(0);
    await user.type(screen.getByLabelText('Search customers'), 'Mona');
    await waitFor(
      () => {
        expect(adminService.getCustomers).toHaveBeenCalledWith(
          expect.objectContaining({ search: 'Mona', offset: 0 }),
        );
      },
      { timeout: 2_000 },
    );

    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => {
      expect(adminService.getCustomers).toHaveBeenCalledWith(
        expect.objectContaining({ search: 'Mona', offset: 20 }),
      );
    });

    await user.click(screen.getByRole('button', { name: 'Block' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Reason'), 'Suspicious activity review');
    await user.click(within(dialog).getByRole('button', { name: 'Block account' }));

    await waitFor(() => {
      expect(adminService.blockAccount).toHaveBeenCalledWith(customerFixture.id, {
        reason: 'Suspicious activity review',
        blocked_until: null,
      });
    });
    expect(await screen.findByText('Customer account blocked.')).toBeInTheDocument();
  });

  it('validates Egyptian phone numbers and creates an agent account', async () => {
    vi.mocked(adminService.createAgent).mockResolvedValue(agentFixture);
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/agents');

    expect((await screen.findAllByText('Karim Shop')).length).toBeGreaterThan(0);
    await user.click(screen.getAllByRole('button', { name: 'Create agent' })[0]);
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Full name'), 'New Agent');
    const phone = within(dialog).getByLabelText('Phone number');
    await user.type(phone, '01412345678');
    await user.type(within(dialog).getByLabelText('Password'), 'CorrectHorse1!');
    await user.type(within(dialog).getByLabelText('Terminal code'), 'TERM-02');
    await user.type(within(dialog).getByLabelText('Shop name'), 'New Shop');
    await user.type(within(dialog).getByLabelText('Shop address'), 'Alexandria');
    await user.click(within(dialog).getByRole('button', { name: 'Create agent' }));

    expect(await within(dialog).findByText(EGYPTIAN_MOBILE_MESSAGE)).toBeInTheDocument();
    expect(phone).toHaveValue('01412345678');
    expect(adminService.createAgent).not.toHaveBeenCalled();

    await user.clear(phone);
    await user.type(phone, '01512345678');
    await user.click(within(dialog).getByRole('button', { name: 'Create agent' }));

    await waitFor(() => {
      expect(adminService.createAgent).toHaveBeenCalledWith({
        phone_number: '01512345678',
        password: 'CorrectHorse1!',
        display_name: 'New Agent',
        email: null,
        terminal_code: 'TERM-02',
        shop_name: 'New Shop',
        shop_address: 'Alexandria',
      });
    });
    expect(await screen.findByText('Agent account created.')).toBeInTheDocument();
  });

  it('filters payments and opens admin payment details without refund approval', async () => {
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/payments');

    expect((await screen.findAllByText('Mona Hassan')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('Pending review').length).toBeGreaterThan(0);
    await user.type(screen.getByLabelText('Search payments'), 'electroco');
    await waitFor(
      () => {
        expect(adminService.getPayments).toHaveBeenCalledWith(
          expect.objectContaining({ search: 'electroco', offset: 0 }),
        );
      },
      { timeout: 2_000 },
    );

    await user.click(screen.getAllByRole('link', { name: /details/i })[0]);
    expect(await screen.findByText('Payment detail')).toBeInTheDocument();
    expect(screen.getByText('Mona Hassan')).toBeInTheDocument();
    expect(screen.getByText('No refund has been requested for this payment.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /approve refund/i })).not.toBeInTheDocument();
  });

  it('keeps admin refunds read-only while support can approve from the queue', async () => {
    vi.mocked(adminService.approveRefund).mockResolvedValue(undefined);
    const user = userEvent.setup();
    seedAdminSession('admin');
    const adminView = renderApp('/admin/refunds');

    expect((await screen.findAllByText('Duplicate payment')).length).toBeGreaterThan(0);
    expect(
      screen.getByText(/Refund approvals remain support-only/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /approve refund/i })).not.toBeInTheDocument();
    adminView.unmount();

    window.sessionStorage.clear();
    seedAdminSession('support');
    renderApp('/admin/support/refunds');
    expect((await screen.findAllByText('Duplicate payment')).length).toBeGreaterThan(0);
    await user.click(screen.getAllByRole('button', { name: 'Approve refund' })[0]);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Approve refund' }));

    await waitFor(() => {
      expect(adminService.approveRefund).toHaveBeenCalledWith(refundFixture.reference);
    });
    expect(
      await screen.findByText('Refund approved and customer wallet credited.'),
    ).toBeInTheDocument();
  });

  it('manages catalog activation with confirmation', async () => {
    vi.mocked(adminService.setBillerActive).mockResolvedValue({
      code: 'electroco',
      name: 'ElectroCo',
      category: 'ELECTRICITY',
      integration_style: 'REST_SYNC',
      active: false,
    });
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/catalog');

    expect(await screen.findByText('Electricity bill')).toBeInTheDocument();
    expect(screen.getByText('Meter number')).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: 'Deactivate' })[0]);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Deactivate' }));

    await waitFor(() => {
      expect(adminService.setBillerActive).toHaveBeenCalledWith('electroco', false);
    });
    expect(await screen.findByText('Biller deactivated.')).toBeInTheDocument();
  });

  it('updates a fee rule with an audit reason', async () => {
    const updatedFees: FeesRules = {
      ...feesFixture,
      fees: { ...feesFixture.fees, electricity: { type: 'fixed', amount: '3.00' } },
    };
    vi.mocked(adminService.updateFeeRule).mockResolvedValue(updatedFees);
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/fees');

    expect(await screen.findByText('Fixed fee: 2.50 EGP')).toBeInTheDocument();
    const row = screen.getByText('electricity').closest('tr');
    expect(row).not.toBeNull();
    await user.click(within(row as HTMLTableRowElement).getByRole('button', { name: 'Edit' }));
    const dialog = await screen.findByRole('dialog');
    const amount = within(dialog).getByLabelText('Fixed amount (EGP)');
    await user.clear(amount);
    await user.type(amount, '3.00');
    await user.type(within(dialog).getByLabelText('Audit reason'), 'Regulatory update');
    await user.click(within(dialog).getByRole('button', { name: 'Save fee rule' }));

    await waitFor(() => {
      expect(adminService.updateFeeRule).toHaveBeenCalledWith(
        'electricity',
        'Regulatory update',
        { type: 'fixed', amount: '3.00' },
      );
    });
    expect(await screen.findByText('Fee rule saved.')).toBeInTheDocument();
  });

  it('updates the fraud velocity rule with confirmation of values', async () => {
    const updatedLimits: AdminLimitsResponse = {
      ...limitsFixture,
      velocity: { max_payments: 8, window_seconds: 60, block_minutes: 10 },
    };
    vi.mocked(adminService.updateVelocity).mockResolvedValue(updatedLimits);
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/limits');

    expect(await screen.findByText('Fraud & velocity rule')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit velocity rule' }));
    const dialog = await screen.findByRole('dialog');
    const maxPayments = within(dialog).getByLabelText('Max payments');
    await user.clear(maxPayments);
    await user.type(maxPayments, '8');
    await user.type(within(dialog).getByLabelText('Audit reason'), 'Tighten velocity');
    await user.click(within(dialog).getByRole('button', { name: 'Save velocity rule' }));

    await waitFor(() => {
      expect(adminService.updateVelocity).toHaveBeenCalledWith('Tighten velocity', {
        max_payments: 8,
        window_seconds: 60,
        block_minutes: 10,
      });
    });
    expect(await screen.findByText('Fraud velocity rule updated.')).toBeInTheDocument();
  });

  it('renders audit entries with filters and pagination', async () => {
    const user = userEvent.setup();
    seedAdminSession('admin');
    renderApp('/admin/audit');

    expect((await screen.findAllByText('Duplicate payment')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('Refund Approved').length).toBeGreaterThan(0);
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => {
      expect(adminService.getAudit).toHaveBeenCalledWith(expect.objectContaining({ offset: 25 }));
    });
    await user.type(screen.getByLabelText('Search audit log'), 'REFUND');
    await waitFor(
      () => {
        expect(adminService.getAudit).toHaveBeenCalledWith(
          expect.objectContaining({ search: 'REFUND', offset: 0 }),
        );
      },
      { timeout: 2_000 },
    );
  });
});

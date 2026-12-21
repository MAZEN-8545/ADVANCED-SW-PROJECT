import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/app/App';
import { AgentAuthProvider } from '@/features/agent/AgentAuthProvider';
import { writeAgentSession } from '@/features/agent/session';
import { AuthProvider } from '@/features/auth/AuthProvider';
import { writeSession } from '@/features/auth/session';
import { queryKeys } from '@/lib/queryKeys';
import {
  agentAccountsService,
  agentAuthService,
  agentCatalogService,
  agentPaymentsService,
  agentWalletService,
} from '@/services/agent';
import type {
  Account,
  Biller,
  InquiryResponse,
  Payment,
  TokenResponse,
  TopUpResponse,
  WalletBalance,
  WalletTransactionsPage,
} from '@/types/api';

vi.mock('@/services/auth', () => ({
  authService: {
    issueToken: vi.fn(),
    refreshToken: vi.fn(),
  },
}));

vi.mock('@/services/adminAuth', () => ({
  adminAuthService: {
    login: vi.fn(),
    refreshToken: vi.fn(),
    getProfile: vi.fn(),
  },
}));

vi.mock('@/services/agent', () => ({
  agentAuthService: {
    login: vi.fn(),
    refreshToken: vi.fn(),
  },
  agentAccountsService: {
    createCustomer: vi.fn(),
    getMe: vi.fn(),
  },
  agentWalletService: {
    getBalance: vi.fn(),
    getTransactions: vi.fn(),
    cardTopUp: vi.fn(),
    agentCashTopUp: vi.fn(),
  },
  agentCatalogService: {
    getBillers: vi.fn(),
  },
  agentPaymentsService: {
    inquire: vi.fn(),
    confirmPayment: vi.fn(),
    getPayments: vi.fn(),
    getPayment: vi.fn(),
    getPaymentEvents: vi.fn(),
    requestRefund: vi.fn(),
  },
}));

const agentToken: TokenResponse = {
  access_token: 'agent-token',
  token_type: 'bearer',
  expires_in: 900,
  role: 'agent',
  account_id: 'agent-1',
};

const agentAccount: Account = {
  id: 'agent-1',
  kind: 'AGENT',
  display_name: 'Karim Shop',
  phone_number: '01112345678',
  email: null,
  status: 'ACTIVE',
  block_reason: null,
  blocked_until: null,
  verification_level: 'VERIFIED',
  terminal_code: 'AGT-001',
  shop_name: 'Karim Market',
  shop_address: 'Cairo',
};

const balanceFixture: WalletBalance = {
  available: '500.00',
  held: '0.00',
  currency: 'EGP',
};

const emptyTransactions: WalletTransactionsPage = {
  items: [],
  total: 0,
  limit: 10,
  offset: 0,
};

const topUpFixture: TopUpResponse = {
  id: 'topup-1',
  status: 'COMPLETED',
  method: 'AGENT_CASH',
  amount: '150.00',
  reference: 'TOPUP-REF-1',
  failure_reason: null,
  ledger_entry_id: 'ledger-1',
  created_at: '2026-12-21T10:00:00Z',
};

const billerFixture: Biller = {
  code: 'AQUACO',
  name: 'AquaCo',
  category: 'WATER',
  services: [
    {
      public_id: 'aquaco-water',
      name: 'AquaCo Water',
      identifier_field: 'meter_number',
      min_amount: '10.00',
      max_amount: '1000.00',
      customer_sets_amount: false,
      input_fields: [
        {
          name: 'meter_number',
          label: 'Meter number',
          display_order: 1,
          is_required: true,
          validation_pattern: null,
        },
      ],
    },
  ],
};

const inquiryFixture: InquiryResponse = {
  reference: 'inquiry-1',
  amount: '100.00',
  fee: '2.50',
  total: '102.50',
  expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
  customer_name: 'Mona Hassan',
  currency: 'EGP',
};

const paymentFixture: Payment = {
  reference: 'payment-1',
  inquiry_reference: inquiryFixture.reference,
  biller_code: 'AQUACO',
  biller_reference: 'BILL-1',
  amount: '100.00',
  fee: '2.50',
  total: '102.50',
  status: 'Completed',
  reason: null,
  created_at: '2026-12-21T10:05:00Z',
  updated_at: '2026-12-21T10:05:01Z',
  query_attempts: 0,
  next_query_at: null,
};

function seedAgentSession() {
  writeAgentSession({
    accessToken: 'agent-token',
    accountId: 'agent-1',
    role: 'agent',
    expiresAt: Date.now() + 10 * 60_000,
  });
}

function renderAgentApp(initialPath: string, suppliedClient?: QueryClient) {
  const queryClient =
    suppliedClient ??
    new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AuthProvider>
          <AgentAuthProvider>
            <App />
          </AgentAuthProvider>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function resetAgentServiceMocks() {
  vi.mocked(agentAuthService.login).mockReset();
  vi.mocked(agentAuthService.refreshToken).mockReset();
  vi.mocked(agentAccountsService.getMe).mockReset().mockResolvedValue(agentAccount);
  vi.mocked(agentWalletService.getBalance).mockReset().mockResolvedValue(balanceFixture);
  vi.mocked(agentWalletService.getTransactions)
    .mockReset()
    .mockResolvedValue(emptyTransactions);
  vi.mocked(agentWalletService.cardTopUp).mockReset();
  vi.mocked(agentWalletService.agentCashTopUp).mockReset();
  vi.mocked(agentCatalogService.getBillers).mockReset().mockResolvedValue([]);
  vi.mocked(agentPaymentsService.inquire).mockReset();
  vi.mocked(agentPaymentsService.confirmPayment).mockReset();
  vi.mocked(agentPaymentsService.getPayments).mockReset().mockResolvedValue([]);
  vi.mocked(agentPaymentsService.getPayment).mockReset();
  vi.mocked(agentPaymentsService.getPaymentEvents).mockReset().mockResolvedValue([]);
  vi.mocked(agentPaymentsService.requestRefund).mockReset();
}

describe('Agent Portal login and route isolation', () => {
  beforeEach(() => {
    resetAgentServiceMocks();
  });

  it('rejects customer-role credentials without creating an agent session', async () => {
    vi.mocked(agentAuthService.login).mockResolvedValue({
      ...agentToken,
      access_token: 'customer-token',
      role: 'customer',
      account_id: 'customer-1',
    });
    const user = userEvent.setup();
    renderAgentApp('/agent/login');

    await user.type(screen.getByLabelText('Phone number'), '01012345678');
    await user.type(screen.getByLabelText('Password'), 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: /sign in to agent portal/i }));

    expect(
      await screen.findByText('This portal is for agent accounts only.'),
    ).toBeInTheDocument();
    expect(agentAuthService.login).toHaveBeenCalledWith({
      phone_number: '01012345678',
      password: 'CorrectHorse1!',
    });
    expect(window.sessionStorage.getItem('paylink.agent.session.v1')).toBeNull();
    expect(window.sessionStorage.getItem('paylink.session.v1')).toBeNull();
    expect(window.sessionStorage.getItem('paylink.admin.session.v1')).toBeNull();
  });

  it('signs an agent in under the isolated session key and opens the overview', async () => {
    vi.mocked(agentAuthService.login).mockResolvedValue(agentToken);
    const user = userEvent.setup();
    renderAgentApp('/agent/login');

    await user.type(screen.getByLabelText('Phone number'), '01112345678');
    await user.type(screen.getByLabelText('Password'), 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: /sign in to agent portal/i }));

    expect(await screen.findByText('Welcome, Karim Shop')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.agent.session.v1')).toContain(
      '"accessToken":"agent-token"',
    );
    expect(window.sessionStorage.getItem('paylink.session.v1')).toBeNull();
    expect(window.sessionStorage.getItem('paylink.admin.session.v1')).toBeNull();
    expect(agentAccountsService.getMe).toHaveBeenCalled();
  });

  it('redirects unauthenticated visitors away from agent pages', async () => {
    renderAgentApp('/agent/wallet');
    expect(await screen.findByText('Agent Portal sign in')).toBeInTheDocument();
    expect(agentWalletService.getBalance).not.toHaveBeenCalled();
  });

  it('does not let a customer session unlock agent pages', async () => {
    writeSession({
      accessToken: 'customer-token',
      accountId: 'customer-1',
      role: 'customer',
      expiresAt: Date.now() + 10 * 60_000,
    });
    renderAgentApp('/agent/wallet');
    expect(await screen.findByText('Agent Portal sign in')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.agent.session.v1')).toBeNull();
    expect(agentWalletService.getBalance).not.toHaveBeenCalled();
  });

  it('does not let an agent session authorize customer routes', async () => {
    seedAgentSession();
    renderAgentApp('/wallet');

    expect(await screen.findByText('Welcome back')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Wallet' })).not.toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.agent.session.v1')).not.toBeNull();
  });

  it('renders agent wallet pages for a valid agent session', async () => {
    seedAgentSession();
    renderAgentApp('/agent/wallet');

    expect(await screen.findByRole('heading', { name: 'Agent wallet' })).toBeInTheDocument();
    expect(await screen.findByText('EGP 500.00')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.agent.session.v1')).not.toBeNull();
  });

  it('keeps agent query data isolated from cached customer query data in the same tab', async () => {
    writeSession({
      accessToken: 'customer-token',
      accountId: 'customer-1',
      role: 'customer',
      expiresAt: Date.now() + 10 * 60_000,
    });
    seedAgentSession();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    queryClient.setQueryData(queryKeys.account, {
      ...agentAccount,
      id: 'customer-1',
      kind: 'CUSTOMER',
      display_name: 'Cached Customer',
    });
    queryClient.setQueryData(queryKeys.walletBalance, {
      available: '9999.00',
      held: '0.00',
      currency: 'EGP',
    });
    renderAgentApp('/agent/wallet', queryClient);

    expect(await screen.findByRole('heading', { name: 'Agent wallet' })).toBeInTheDocument();
    expect(await screen.findByText('EGP 500.00')).toBeInTheDocument();
    expect(screen.queryByText('EGP 9,999.00')).not.toBeInTheDocument();
    expect(await screen.findByText('Karim Shop')).toBeInTheDocument();
    expect(screen.queryByText('Cached Customer')).not.toBeInTheDocument();
    expect(queryClient.getQueryData(['agent', 'wallet', 'balance'])).toEqual(balanceFixture);
    expect(queryClient.getQueryData(queryKeys.walletBalance)).toEqual({
      available: '9999.00',
      held: '0.00',
      currency: 'EGP',
    });
  });
});

describe('Agent Portal operations', () => {
  beforeEach(() => {
    resetAgentServiceMocks();
  });

  it('tops up a customer with cash through the agent cash endpoint', async () => {
    seedAgentSession();
    vi.mocked(agentWalletService.agentCashTopUp).mockResolvedValue(topUpFixture);
    const user = userEvent.setup();
    renderAgentApp('/agent/top-up-cash');

    await user.type(screen.getByLabelText('Customer phone number'), '01012345678');
    await user.type(screen.getByLabelText('Amount (EGP)'), '150');
    await user.click(screen.getByRole('button', { name: 'Top up customer' }));

    await waitFor(() => {
      expect(agentWalletService.agentCashTopUp).toHaveBeenCalledWith(
        { customer_phone_number: '01012345678', amount: '150.00' },
        expect.any(String),
      );
    });
    const idempotencyKey = vi.mocked(agentWalletService.agentCashTopUp).mock.calls[0]?.[1];
    expect(idempotencyKey).toBeTruthy();
    expect(await screen.findByText('Customer top-up completed')).toBeInTheDocument();
    expect(screen.getByText('TOPUP-REF-1')).toBeInTheDocument();
  });

  it('funds the agent wallet with a card top-up using the agent HTTP client', async () => {
    seedAgentSession();
    vi.mocked(agentWalletService.cardTopUp).mockResolvedValue({
      ...topUpFixture,
      method: 'SIMULATED_CARD',
      reference: 'CARD-REF-1',
    });
    const user = userEvent.setup();
    renderAgentApp('/agent/wallet');

    await user.type(await screen.findByLabelText('Amount (EGP)'), '250');
    await user.type(screen.getByLabelText('Card token'), 'ok_card');
    await user.click(screen.getByRole('button', { name: 'Top up EGP' }));

    await waitFor(() => {
      expect(agentWalletService.cardTopUp).toHaveBeenCalledWith(
        { amount: '250.00', card_token: 'ok_card' },
        expect.any(String),
      );
    });
    expect(await screen.findByText('Top-up completed')).toBeInTheDocument();
    expect(screen.getByText('CARD-REF-1')).toBeInTheDocument();
  });

  it('runs an agent inquiry, confirmation and routes results to agent payment pages', async () => {
    seedAgentSession();
    vi.mocked(agentCatalogService.getBillers).mockResolvedValue([billerFixture]);
    vi.mocked(agentPaymentsService.inquire).mockResolvedValue(inquiryFixture);
    vi.mocked(agentPaymentsService.confirmPayment).mockResolvedValue(paymentFixture);
    vi.mocked(agentPaymentsService.getPayment).mockResolvedValue(paymentFixture);
    const user = userEvent.setup();
    renderAgentApp('/agent/pay-bills');

    await user.click(await screen.findByRole('button', { name: /AquaCo/ }));
    await user.click(await screen.findByRole('button', { name: /AquaCo Water/ }));
    await user.type(screen.getByLabelText('Meter number'), '123456');
    await user.click(screen.getByRole('button', { name: 'Get bill inquiry' }));

    await waitFor(() => {
      expect(agentPaymentsService.inquire).toHaveBeenCalledWith({
        service_id: 'aquaco-water',
        fields: { meter_number: '123456' },
      });
    });
    const confirmButton = await screen.findByRole('button', {
      name: /Confirm payment · EGP 102\.50/,
    });
    await user.click(confirmButton);

    await waitFor(() => {
      expect(agentPaymentsService.confirmPayment).toHaveBeenCalledWith(
        'inquiry-1',
        expect.any(String),
      );
    });
    const confirmKey = vi.mocked(agentPaymentsService.confirmPayment).mock.calls[0]?.[1];
    expect(confirmKey).toBeTruthy();
    expect(await screen.findByText('Payment completed')).toBeInTheDocument();
    const detailsLink = screen.getByRole('link', { name: /View payment details/ });
    expect(detailsLink).toHaveAttribute('href', '/agent/payments/payment-1');
  });

  it('uses agent payment links in history and opens details with agent endpoints', async () => {
    seedAgentSession();
    vi.mocked(agentCatalogService.getBillers).mockResolvedValue([billerFixture]);
    vi.mocked(agentPaymentsService.getPayments).mockResolvedValue([paymentFixture]);
    vi.mocked(agentPaymentsService.getPayment).mockResolvedValue(paymentFixture);
    vi.mocked(agentPaymentsService.getPaymentEvents).mockResolvedValue([]);
    const user = userEvent.setup();
    renderAgentApp('/agent/payments');

    expect(await screen.findByRole('heading', { name: 'Payment history' })).toBeInTheDocument();
    const detailsLinks = await screen.findAllByRole('link', { name: /View details/ });
    expect(detailsLinks[0]).toHaveAttribute('href', '/agent/payments/payment-1');

    await user.click(detailsLinks[0]);
    expect(await screen.findByRole('heading', { name: 'Payment details' })).toBeInTheDocument();
    await waitFor(() => {
      expect(agentPaymentsService.getPayment).toHaveBeenCalledWith('payment-1');
      expect(agentPaymentsService.getPaymentEvents).toHaveBeenCalledWith('payment-1', 100, 0);
    });
  });
});

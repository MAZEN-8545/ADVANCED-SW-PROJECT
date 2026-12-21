import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/app/App';
import { AuthProvider } from '@/features/auth/AuthProvider';
import { writeAdminSession } from '@/features/admin/session';
import { AdminAuthProvider } from '@/features/admin/AdminAuthProvider';
import { AdminToastProvider } from '@/features/admin/AdminToastProvider';
import { adminAuthService } from '@/services/adminAuth';
import { adminService } from '@/services/admin';
import { authService } from '@/services/auth';
import type { AdminAgent, AdminTokenResponse } from '@/types/api';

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
  account_id: 'staff-admin',
  username: 'admin',
  display_name: 'Fresh Admin',
};

const supportToken: AdminTokenResponse = {
  ...adminToken,
  access_token: 'support-token',
  account_id: 'staff-support',
  username: 'support.agent',
  role: 'support',
};

const agentFixture: AdminAgent = {
  id: '22222222-2222-2222-2222-222222222222',
  kind: 'AGENT',
  display_name: 'Fresh Agent',
  phone_number: '01112345678',
  email: null,
  status: 'ACTIVE',
  block_reason: null,
  blocked_until: null,
  verification_level: null,
  wallet_available: '0.00',
  wallet_held: '0.00',
  terminal_code: 'FRESH-1',
  shop_name: 'Fresh Shop',
  shop_address: 'Cairo',
};

const overview = {
  total_customers: 0,
  total_agents: 0,
  total_payments: 0,
  successful_payments: 0,
  failed_payments: 0,
  refunded_payments: 0,
  pending_payments: 0,
  refunds_pending: 0,
  refunds_approved: 0,
  total_transaction_value: '0.00',
  fees_earned: '0.00',
  commissions_paid: '0.00',
};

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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(adminService.getOverview).mockResolvedValue(overview);
  vi.mocked(adminService.getDailyStats).mockResolvedValue([]);
  vi.mocked(adminService.getAgents).mockResolvedValue({
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminService.getSupportRefunds).mockResolvedValue({
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  vi.mocked(adminAuthService.refreshToken).mockResolvedValue({
    access_token: 'refreshed',
    token_type: 'bearer',
    expires_in: 900,
    role: 'admin',
    account_id: 'staff-admin',
  });
  vi.mocked(authService.refreshToken).mockResolvedValue({
    access_token: 'refreshed',
    token_type: 'bearer',
    expires_in: 900,
    role: 'customer',
    account_id: 'customer-id',
  });
});

describe('Admin Portal fresh admin Agents access', () => {
  it('shows Agents navigation after a fresh admin login and creates agents', async () => {
    vi.mocked(adminAuthService.login).mockResolvedValue(adminToken);
    vi.mocked(adminService.createAgent).mockResolvedValue(agentFixture);
    const user = userEvent.setup();
    renderApp('/admin/login');

    await user.type(screen.getByLabelText('Username'), 'admin');
    await user.type(screen.getByLabelText('Password'), 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: /sign in to admin portal/i }));

    expect(await screen.findByText('Operations dashboard')).toBeInTheDocument();
    const agentsLink = screen.getByRole('link', { name: 'Agents' });
    expect(agentsLink).toBeInTheDocument();
    await user.click(agentsLink);

    expect(await screen.findByRole('heading', { name: 'Agents' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Create agent' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Full name'), 'Fresh Agent');
    await user.type(within(dialog).getByLabelText('Phone number'), '01112345678');
    await user.type(within(dialog).getByLabelText('Password'), 'CorrectHorse1!');
    await user.type(within(dialog).getByLabelText('Terminal code'), 'FRESH-1');
    await user.type(within(dialog).getByLabelText('Shop name'), 'Fresh Shop');
    await user.type(within(dialog).getByLabelText('Shop address'), 'Cairo');
    await user.click(within(dialog).getByRole('button', { name: 'Create agent' }));

    await waitFor(() => {
      expect(adminService.createAgent).toHaveBeenCalledWith({
        phone_number: '01112345678',
        password: 'CorrectHorse1!',
        display_name: 'Fresh Agent',
        email: null,
        terminal_code: 'FRESH-1',
        shop_name: 'Fresh Shop',
        shop_address: 'Cairo',
      });
    });
    expect(await screen.findByText('Agent account created.')).toBeInTheDocument();
  });

  it('keeps support accounts off the Agents navigation and page', async () => {
    vi.mocked(adminAuthService.login).mockResolvedValue(supportToken);
    const user = userEvent.setup();
    renderApp('/admin/login');

    await user.type(screen.getByLabelText('Username'), 'support.agent');
    await user.type(screen.getByLabelText('Password'), 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: /sign in to admin portal/i }));

    expect(await screen.findByText('Support refund queue')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Agents' })).not.toBeInTheDocument();

    writeAdminSession({
      accessToken: 'support-token',
      accountId: 'staff-support',
      username: 'support.agent',
      displayName: 'Support Agent',
      role: 'support',
      expiresAt: Date.now() + 10 * 60_000,
    });
    const rerender = renderApp('/admin/agents');
    expect(await within(rerender.container).findByText('Support refund queue')).toBeInTheDocument();
    expect(adminService.getAgents).not.toHaveBeenCalled();
  });
});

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
import type { AdminCatalogResponse, FeesRules } from '@/types/api';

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

const feesFixture: FeesRules = {
  fees: {},
  promotion: { biller: null, start_date: null, end_date: null },
  commission: { agent_share_of_fee: '0.40' },
};

const unsupportedCatalog: AdminCatalogResponse = {
  billers: [
    {
      code: 'newco',
      name: 'NewCo',
      category: 'WATER',
      integration_style: 'REST_SYNC',
      active: true,
      adapter_supported: false,
      services: [],
    },
  ],
};

const catalogMissingFee: AdminCatalogResponse = {
  billers: [
    {
      code: 'ELECTROCO',
      name: 'ElectroCo',
      category: 'ELECTRICITY',
      integration_style: 'REST_SYNC',
      active: true,
      adapter_supported: true,
      services: [
        {
          public_id: 'electricity',
          name: 'Electricity bill',
          identifier_field: 'meter_number',
          min_amount: '5.00',
          max_amount: '1000.00',
          customer_sets_amount: false,
          active: true,
          fee_rule_configured: false,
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

const catalogWithFee: AdminCatalogResponse = {
  billers: [
    {
      ...catalogMissingFee.billers[0],
      services: [
        {
          ...catalogMissingFee.billers[0].services[0],
          fee_rule_configured: true,
        },
      ],
    },
  ],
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
  writeAdminSession({
    accessToken: 'admin-token',
    accountId: 'staff-admin',
    username: 'admin',
    displayName: 'Admin',
    role: 'admin',
    expiresAt: Date.now() + 10 * 60_000,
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
  vi.mocked(adminService.getFees).mockResolvedValue(feesFixture);
});

describe('Admin catalog payability diagnostics', () => {
  it('warns when a biller has no integration adapter and marks it as not payable', async () => {
    vi.mocked(adminService.getCatalog).mockResolvedValue(unsupportedCatalog);
    renderApp('/admin/catalog');

    expect(await screen.findByText('NewCo')).toBeInTheDocument();
    expect(screen.getByText(/Integration work required/i)).toBeInTheDocument();
    expect(
      screen.getByText(/No biller adapter is implemented for code newco/i),
    ).toBeInTheDocument();
    expect(screen.getByText('Not payable')).toBeInTheDocument();
  });

  it('warns about a missing fee rule and lets the admin configure it from the catalog', async () => {
    const updatedFees: FeesRules = {
      fees: { electricity: { type: 'fixed', amount: '2.50' } },
      promotion: feesFixture.promotion,
      commission: feesFixture.commission,
    };
    vi.mocked(adminService.getCatalog)
      .mockResolvedValueOnce(catalogMissingFee)
      .mockResolvedValue(catalogWithFee);
    vi.mocked(adminService.updateFeeRule).mockResolvedValue(updatedFees);
    const user = userEvent.setup();
    renderApp('/admin/catalog');

    expect(await screen.findByText('Electricity bill')).toBeInTheDocument();
    expect(screen.getByText('Fee rule missing')).toBeInTheDocument();
    expect(
      screen.getByText(/No fee rule is configured for this service/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Configure fee rule' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Fee key')).toHaveValue('electricity');
    expect(within(dialog).getByLabelText('Fee key')).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Fixed amount (EGP)'), '2.50');
    await user.type(within(dialog).getByLabelText('Audit reason'), 'Initial fee setup');
    await user.click(within(dialog).getByRole('button', { name: 'Save fee rule' }));

    await waitFor(() => {
      expect(adminService.updateFeeRule).toHaveBeenCalledWith(
        'electricity',
        'Initial fee setup',
        { type: 'fixed', amount: '2.50' },
      );
    });
    expect(await screen.findByText('Fee rule saved.')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText('Fee rule missing')).not.toBeInTheDocument();
    });
    expect(adminService.getCatalog).toHaveBeenCalledTimes(2);
  });
});

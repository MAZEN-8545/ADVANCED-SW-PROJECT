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
import type { AdminCatalogResponse } from '@/types/api';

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

const emptyCatalog: AdminCatalogResponse = { billers: [] };

const billerOnlyCatalog: AdminCatalogResponse = {
  billers: [
    {
      code: 'newco',
      name: 'NewCo',
      category: 'ELECTRICITY',
      integration_style: null,
      active: true,
      services: [],
    },
  ],
};

const catalogWithService: AdminCatalogResponse = {
  billers: [
    {
      ...billerOnlyCatalog.billers[0],
      services: [
        {
          public_id: 'new-service',
          name: 'New Service',
          identifier_field: 'meter_number',
          min_amount: '5.00',
          max_amount: '100.00',
          customer_sets_amount: false,
          active: true,
          input_fields: [
            {
              id: '66666666-6666-6666-6666-666666666666',
              name: 'meter_number',
              label: 'Meter number',
              display_order: 1,
              is_required: true,
              validation_pattern: null,
            },
          ],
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
  vi.mocked(adminService.getCatalog).mockResolvedValue(catalogWithService);
  vi.mocked(adminService.createBiller).mockResolvedValue({
    code: 'newco',
    name: 'NewCo',
    category: 'ELECTRICITY',
    integration_style: null,
    active: true,
  });
  vi.mocked(adminService.createService).mockResolvedValue({
    public_id: 'new-service',
    name: 'New Service',
    identifier_field: 'meter_number',
    min_amount: '5.00',
    max_amount: '100.00',
    customer_sets_amount: false,
    active: true,
  });
  vi.mocked(adminService.addInputField).mockResolvedValue({
    id: '66666666-6666-6666-6666-666666666666',
    name: 'meter_number',
    label: 'Meter number',
    display_order: 1,
    is_required: true,
    validation_pattern: null,
  });
});

describe('Admin catalog creation', () => {
  it('creates a biller and a service with its required identifier field, then shows them', async () => {
    vi.mocked(adminService.getCatalog)
      .mockResolvedValueOnce(emptyCatalog)
      .mockResolvedValueOnce(billerOnlyCatalog)
      .mockResolvedValue(catalogWithService);
    const user = userEvent.setup();
    renderApp('/admin/catalog');

    expect(await screen.findByText('No billers configured')).toBeInTheDocument();

    await user.click(screen.getAllByRole('button', { name: 'Add biller' })[0]);
    let dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Biller code'), 'newco');
    await user.type(within(dialog).getByLabelText('Name'), 'NewCo');
    await user.click(within(dialog).getByRole('button', { name: 'Add biller' }));

    expect(await screen.findByText('NewCo')).toBeInTheDocument();
    expect(adminService.createBiller).toHaveBeenCalledWith({
      code: 'newco',
      name: 'NewCo',
      category: 'ELECTRICITY',
      integration_style: null,
    });

    await user.click(screen.getByRole('button', { name: 'Add service' }));
    dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Service public ID'), 'new-service');
    await user.type(within(dialog).getByLabelText('Name'), 'New Service');
    await user.type(within(dialog).getByLabelText('Identifier field'), 'meter_number');
    const minAmount = within(dialog).getByLabelText('Minimum amount');
    await user.clear(minAmount);
    await user.type(minAmount, '5.00');
    const maxAmount = within(dialog).getByLabelText('Maximum amount');
    await user.clear(maxAmount);
    await user.type(maxAmount, '100.00');
    await user.click(within(dialog).getByRole('button', { name: 'Add service' }));

    await waitFor(() => {
      expect(adminService.createService).toHaveBeenCalledWith('newco', {
        public_id: 'new-service',
        name: 'New Service',
        identifier_field: 'meter_number',
        min_amount: '5.00',
        max_amount: '100.00',
        customer_sets_amount: false,
      });
    });
    await waitFor(() => {
      expect(adminService.addInputField).toHaveBeenCalledWith('new-service', {
        name: 'meter_number',
        label: 'Meter number',
        display_order: 1,
        is_required: true,
        validation_pattern: null,
      });
    });

    expect(await screen.findByText('New Service')).toBeInTheDocument();
    expect(screen.getByText('new-service')).toBeInTheDocument();
    expect(screen.getByText('Meter number')).toBeInTheDocument();
  });
});

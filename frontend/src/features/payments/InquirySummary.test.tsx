import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AxiosError, type AxiosResponse } from 'axios';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ServicePaymentForm } from '@/features/billers/ServicePaymentForm';
import { InquirySummary } from './InquirySummary';
import { paymentsService } from '@/services/payments';
import type { Biller, CatalogService, InquiryResponse } from '@/types/api';

vi.mock('@/services/payments', () => ({
  paymentsService: {
    inquire: vi.fn(),
    confirmPayment: vi.fn(),
  },
}));

const futureExpiry = new Date(Date.now() + 10 * 60_000).toISOString();

function renderSummary(inquiry: InquiryResponse, billerName = 'ElectroCo') {
  return render(
    <InquirySummary
      inquiry={inquiry}
      billerName={billerName}
      serviceName="Prepaid electricity"
      identifierSummary={[{ label: 'Meter number', value: '12345678' }]}
      errorMessage={null}
      onConfirm={() => undefined}
      isConfirming={false}
      onRefreshQuote={() => undefined}
      isRefreshingQuote={false}
    />,
  );
}

function inquiry(amount: string, customerName: string, currency: string | null): InquiryResponse {
  const value = Number(amount);
  return {
    reference: '00000000-0000-0000-0000-000000000001',
    amount,
    fee: '2.50',
    total: (value + 2.5).toFixed(2),
    expires_at: futureExpiry,
    customer_name: customerName,
    currency,
  };
}

function APIValidationError(message: string): AxiosError {
  return new AxiosError(
    'Request failed with status code 422',
    'ERR_BAD_REQUEST',
    undefined,
    undefined,
    {
      status: 422,
      statusText: 'Unprocessable Entity',
      headers: {},
      config: {},
      data: { detail: message },
    } as AxiosResponse,
  );
}

const electrocoService: CatalogService = {
  public_id: 'electroco-prepaid',
  name: 'Prepaid electricity',
  identifier_field: 'meter_number',
  min_amount: '10.00',
  max_amount: '5000.00',
  customer_sets_amount: false,
  input_fields: [
    {
      name: 'meter_number',
      label: 'Meter number',
      display_order: 1,
      is_required: true,
      validation_pattern: '^[0-9]{8}$',
    },
  ],
};

const aquacoService: CatalogService = {
  public_id: 'aquaco-water',
  name: 'Water bill',
  identifier_field: 'meter_number',
  min_amount: '10.00',
  max_amount: '5000.00',
  customer_sets_amount: false,
  input_fields: [
    {
      name: 'meter_number',
      label: 'Meter number',
      display_order: 1,
      is_required: true,
      validation_pattern: '^[0-9]{8}$',
    },
  ],
};

function biller(code: string, name: string, service: CatalogService): Biller {
  return { code, name, category: 'ELECTRICITY', services: [service] };
}

function renderForm(service: CatalogService, name = 'ElectroCo') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ServicePaymentForm
          biller={biller('ELECTROCO', name, service)}
          service={service}
          onPayAnother={() => undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('inquiry summary', () => {
  it('shows ElectroCo customer details, bill amount and fee', () => {
    renderSummary(inquiry('350.00', 'Test Customer', 'EGP'));
    expect(screen.getByText('Customer name')).toBeInTheDocument();
    expect(screen.getByText('Test Customer')).toBeInTheDocument();
    expect(screen.getByText('EGP 350.00')).toBeInTheDocument();
    expect(screen.getByText('EGP 2.50')).toBeInTheDocument();
    expect(screen.getByText('EGP 352.50')).toBeInTheDocument();
  });

  it('shows AquaCo customer details and bill amount', () => {
    const aquaco = inquiry('240.00', 'Test Customer', 'EGP');
    renderSummary(aquaco, 'AquaCo');
    expect(screen.getByText('Test Customer')).toBeInTheDocument();
    expect(screen.getByText('EGP 240.00')).toBeInTheDocument();
    expect(screen.getByText('EGP 242.50')).toBeInTheDocument();
  });

  it('falls back to EGP when the biller does not return a currency', () => {
    renderSummary(inquiry('240.00', 'Test Customer', null));
    expect(screen.getByText('EGP 240.00')).toBeInTheDocument();
  });
});

describe('service payment form inquiry flow', () => {
  beforeEach(() => {
    vi.mocked(paymentsService.inquire).mockReset();
  });

  it('displays the biller-returned customer name and amount after an inquiry', async () => {
    vi.mocked(paymentsService.inquire).mockResolvedValue(
      inquiry('350.00', 'Test Customer', 'EGP'),
    );
    const user = userEvent.setup();
    renderForm(electrocoService);

    await user.type(screen.getByLabelText('Meter number'), '12345678');
    await user.click(screen.getByRole('button', { name: 'Get bill inquiry' }));

    expect(await screen.findByText('Test Customer')).toBeInTheDocument();
    expect(screen.getByText('EGP 350.00')).toBeInTheDocument();
    expect(paymentsService.inquire).toHaveBeenCalledWith({
      service_id: 'electroco-prepaid',
      fields: { meter_number: '12345678' },
    });
  });

  it.each([
    [
      'electroco-prepaid',
      electrocoService,
      'ElectroCo',
      '99999999',
      'The electricity meter number does not exist or is not registered.',
    ],
    [
      'aquaco-water',
      aquacoService,
      'AquaCo',
      '11111111',
      'The water meter number does not exist.',
    ],
  ])(
    'shows the invalid-meter error returned for %s',
    async (_serviceId, service, name, meter, message) => {
      vi.mocked(paymentsService.inquire).mockRejectedValue(APIValidationError(message));
      const user = userEvent.setup();
      renderForm(service, name);

      await user.type(screen.getByLabelText('Meter number'), meter);
      await user.click(screen.getByRole('button', { name: 'Get bill inquiry' }));

      await waitFor(() => {
        expect(screen.getByText(message)).toBeInTheDocument();
      });
      expect(screen.getByText('Inquiry could not be completed')).toBeInTheDocument();
    },
  );
});

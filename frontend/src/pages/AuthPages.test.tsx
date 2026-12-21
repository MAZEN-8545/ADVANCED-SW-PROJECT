import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AxiosError, type AxiosResponse } from 'axios';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '@/features/auth/AuthProvider';
import { EGYPTIAN_MOBILE_MESSAGE } from '@/features/auth/schemas';
import { LoginPage } from './LoginPage';
import { RegisterPage } from './RegisterPage';
import { accountsService } from '@/services/accounts';
import { authService } from '@/services/auth';
import type { TokenResponse } from '@/types/api';

vi.mock('@/services/auth', () => ({
  authService: {
    issueToken: vi.fn(),
    refreshToken: vi.fn(),
  },
}));

vi.mock('@/services/accounts', () => ({
  accountsService: {
    createCustomer: vi.fn(),
    getMe: vi.fn(),
  },
}));

const tokenResponse: TokenResponse = {
  access_token: 'signed-token',
  token_type: 'bearer',
  expires_in: 900,
  role: 'customer',
  account_id: 'acc-1',
};

function renderAuthPage(path: '/login' | '/register') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/" element={<div>Dashboard screen</div>} />
          </Routes>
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

describe('login page', () => {
  beforeEach(() => {
    vi.mocked(authService.issueToken).mockReset();
    vi.mocked(accountsService.createCustomer).mockReset();
  });

  it('accepts a valid Egyptian phone, toggles password visibility and signs in', async () => {
    vi.mocked(authService.issueToken).mockResolvedValue(tokenResponse);
    const user = userEvent.setup();
    renderAuthPage('/login');

    const phone = screen.getByLabelText('Phone number');
    await user.type(phone, '01012345678');
    expect(phone).toHaveValue('01012345678');

    const password = screen.getByLabelText('Password');
    expect(password).toHaveAttribute('type', 'password');
    await user.type(password, 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: 'Show password' }));
    expect(password).toHaveAttribute('type', 'text');
    expect(screen.getByRole('button', { name: 'Hide password' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    await user.click(screen.getByRole('button', { name: /sign in securely/i }));

    await waitFor(() => {
      expect(authService.issueToken).toHaveBeenCalledWith({
        phone_number: '01012345678',
        password: 'CorrectHorse1!',
      });
    });
    expect(await screen.findByText('Dashboard screen')).toBeInTheDocument();
  });

  it('shows the exact phone validation message without altering invalid input', async () => {
    const user = userEvent.setup();
    renderAuthPage('/login');

    const phone = screen.getByLabelText('Phone number');
    await user.type(phone, '01412345678');
    expect(phone).toHaveValue('01412345678');
    await user.click(screen.getByRole('button', { name: /sign in securely/i }));

    expect(await screen.findByText(EGYPTIAN_MOBILE_MESSAGE)).toBeInTheDocument();
    expect(phone).toHaveValue('01412345678');
    expect(screen.getByText('Password is required')).toBeInTheDocument();
    expect(authService.issueToken).not.toHaveBeenCalled();
  });

  it('shows a clear error for a 401 without storing a session', async () => {
    vi.mocked(authService.issueToken).mockRejectedValue(unauthorizedError());
    const user = userEvent.setup();
    renderAuthPage('/login');

    await user.type(screen.getByLabelText('Phone number'), '01012345678');
    await user.type(screen.getByLabelText('Password'), 'WrongPassword1!');
    await user.click(screen.getByRole('button', { name: /sign in securely/i }));

    expect(
      await screen.findByText(
        'Incorrect phone number or password. Check your details and try again.',
      ),
    ).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.session.v1')).toBeNull();
  });
});

describe('registration page', () => {
  beforeEach(() => {
    vi.mocked(authService.issueToken).mockReset();
    vi.mocked(accountsService.createCustomer).mockReset();
  });

  it('creates the customer with a password, toggles visibility and signs in', async () => {
    vi.mocked(accountsService.createCustomer).mockResolvedValue({
      id: 'acc-1',
      kind: 'CUSTOMER',
      display_name: 'Mona Hassan',
      phone_number: '01012345678',
      email: null,
      status: 'ACTIVE',
      block_reason: null,
      blocked_until: null,
      verification_level: 'BASIC',
    });
    vi.mocked(authService.issueToken).mockResolvedValue(tokenResponse);
    const user = userEvent.setup();
    renderAuthPage('/register');

    await user.type(screen.getByLabelText('Full name'), 'Mona Hassan');
    const phone = screen.getByLabelText('Phone number');
    await user.type(phone, '01512345678');
    expect(phone).toHaveValue('01512345678');

    const password = screen.getByLabelText('Password');
    await user.type(password, 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: 'Show password' }));
    expect(password).toHaveAttribute('type', 'text');
    await user.click(screen.getByRole('button', { name: 'Hide password' }));
    expect(password).toHaveAttribute('type', 'password');

    await user.click(screen.getByRole('button', { name: /create account/i }));

    await waitFor(() => {
      expect(accountsService.createCustomer).toHaveBeenCalledWith({
        display_name: 'Mona Hassan',
        phone_number: '01512345678',
        password: 'CorrectHorse1!',
      });
      expect(authService.issueToken).toHaveBeenCalledWith({
        phone_number: '01512345678',
        password: 'CorrectHorse1!',
      });
    });
    expect(await screen.findByText('Dashboard screen')).toBeInTheDocument();
  });

  it('validates password length and Egyptian phone format before submitting', async () => {
    const user = userEvent.setup();
    renderAuthPage('/register');

    await user.type(screen.getByLabelText('Full name'), 'Mona Hassan');
    await user.type(screen.getByLabelText('Phone number'), '01212345678');
    await user.type(screen.getByLabelText('Password'), 'short');
    await user.click(screen.getByRole('button', { name: /create account/i }));

    expect(await screen.findByText('Password must be at least 8 characters')).toBeInTheDocument();
    expect(accountsService.createCustomer).not.toHaveBeenCalled();
  });

  it('rejects an invalid Egyptian phone with the exact message and does not sanitize it', async () => {
    const user = userEvent.setup();
    renderAuthPage('/register');

    await user.type(screen.getByLabelText('Full name'), 'Mona Hassan');
    const phone = screen.getByLabelText('Phone number');
    await user.type(phone, '010123456789');
    await user.type(screen.getByLabelText('Password'), 'CorrectHorse1!');
    await user.click(screen.getByRole('button', { name: /create account/i }));

    expect(await screen.findByText(EGYPTIAN_MOBILE_MESSAGE)).toBeInTheDocument();
    expect(phone).toHaveValue('010123456789');
    expect(accountsService.createCustomer).not.toHaveBeenCalled();
  });
});

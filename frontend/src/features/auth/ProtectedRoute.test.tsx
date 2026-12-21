import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { AuthProvider } from './AuthProvider';
import { GuestRoute } from './GuestRoute';
import { ProtectedRoute } from './ProtectedRoute';
import { writeSession } from './session';

function renderRoutes(initialPath: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AuthProvider>
          <Routes>
            <Route element={<GuestRoute />}>
              <Route path="/login" element={<div>Login screen</div>} />
            </Route>
            <Route element={<ProtectedRoute />}>
              <Route path="/" element={<div>Dashboard screen</div>} />
              <Route path="/wallet" element={<div>Wallet screen</div>} />
            </Route>
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function seedSession(role: string, expiresAt = Date.now() + 10 * 60_000) {
  writeSession({
    accessToken: 'test-token',
    accountId: 'acc-1',
    role,
    expiresAt,
  });
}

describe('route guards', () => {
  it('redirects unauthenticated visitors from protected pages to login', () => {
    renderRoutes('/wallet');
    expect(screen.getByText('Login screen')).toBeInTheDocument();
    expect(screen.queryByText('Wallet screen')).not.toBeInTheDocument();
  });

  it('allows a valid customer session to view protected pages', () => {
    seedSession('customer');
    renderRoutes('/wallet');
    expect(screen.getByText('Wallet screen')).toBeInTheDocument();
  });

  it('rejects non-customer sessions and clears them from storage', () => {
    seedSession('admin');
    renderRoutes('/wallet');
    expect(screen.getByText('Login screen')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.session.v1')).toBeNull();
  });

  it('clears an expired session before rendering a protected page', () => {
    seedSession('customer', Date.now() - 1_000);
    renderRoutes('/wallet');
    expect(screen.getByText('Login screen')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('paylink.session.v1')).toBeNull();
  });

  it('sends an authenticated customer away from the login page', () => {
    seedSession('customer');
    renderRoutes('/login');
    expect(screen.getByText('Dashboard screen')).toBeInTheDocument();
  });
});

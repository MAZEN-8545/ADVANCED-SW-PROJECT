import type { ReactNode } from 'react';
import { BrowserRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AuthProvider } from '@/features/auth/AuthProvider';
import { AgentAuthProvider } from '@/features/agent/AgentAuthProvider';
import { AdminAuthProvider } from '@/features/admin/AdminAuthProvider';
import { AdminToastProvider } from '@/features/admin/AdminToastProvider';
import { normalizeApiError } from '@/lib/apiError';
import { DirectionProvider } from '@/lib/i18n';

function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 15_000,
        retry: (failureCount, error) => {
          const normalized = normalizeApiError(error);
          if (normalized.status === 401 || normalized.status === 403) return false;
          if (normalized.status !== null && normalized.status < 500) return false;
          return failureCount < 1;
        },
      },
      mutations: {
        retry: false,
      },
    },
  });
}

// eslint-disable-next-line react-refresh/only-export-components
export const queryClient = createQueryClient();

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={queryClient}>
      <DirectionProvider>
        <BrowserRouter>
          <AuthProvider>
            <AdminToastProvider>
              <AdminAuthProvider>
                <AgentAuthProvider>{children}</AgentAuthProvider>
              </AdminAuthProvider>
            </AdminToastProvider>
          </AuthProvider>
        </BrowserRouter>
      </DirectionProvider>
    </QueryClientProvider>
  );
}

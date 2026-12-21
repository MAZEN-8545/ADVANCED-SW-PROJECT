import axios from 'axios';
import { env } from '@/lib/env';

/**
 * Dedicated Axios client for the Admin Portal.
 *
 * It has its own token provider and unauthorized handler so customer session
 * state can never authorize admin requests and vice versa.
 */
export const adminHttp = axios.create({
  baseURL: env.apiBaseUrl || undefined,
  timeout: 30000,
  headers: {
    Accept: 'application/json',
  },
});

let adminTokenProvider: () => string | null = () => null;
let adminUnauthorizedHandler: (() => void) | null = null;

export function configureAdminHttpAuth(provider: () => string | null): void {
  adminTokenProvider = provider;
}

export function setAdminUnauthorizedHandler(handler: (() => void) | null): void {
  adminUnauthorizedHandler = handler;
}

adminHttp.interceptors.request.use((config) => {
  const token = adminTokenProvider();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

adminHttp.interceptors.response.use(
  (response) => response,
  (error: unknown) => {
    if (axios.isAxiosError(error) && error.response?.status === 401) {
      const url = error.config?.url ?? '';
      const isCredentialRequest =
        url.startsWith('/auth/admin/token') || url.startsWith('/auth/refresh');
      if (!isCredentialRequest) {
        adminUnauthorizedHandler?.();
      }
    }
    return Promise.reject(error);
  },
);

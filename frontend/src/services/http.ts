import axios from 'axios';
import { env } from '@/lib/env';

export const http = axios.create({
  baseURL: env.apiBaseUrl || undefined,
  timeout: 30000,
  headers: {
    Accept: 'application/json',
  },
});

let tokenProvider: () => string | null = () => null;
let unauthorizedHandler: (() => void) | null = null;

export function configureHttpAuth(provider: () => string | null): void {
  tokenProvider = provider;
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

http.interceptors.request.use((config) => {
  const token = tokenProvider();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

http.interceptors.response.use(
  (response) => response,
  (error: unknown) => {
    if (axios.isAxiosError(error) && error.response?.status === 401) {
      const url = error.config?.url ?? '';
      const isCredentialRequest =
        url.startsWith('/auth/token') || url.startsWith('/auth/refresh');
      if (!isCredentialRequest) {
        unauthorizedHandler?.();
      }
    }
    return Promise.reject(error);
  },
);

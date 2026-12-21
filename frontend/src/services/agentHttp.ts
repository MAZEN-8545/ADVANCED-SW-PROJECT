import axios from 'axios';
import { env } from '@/lib/env';

/**
 * Dedicated Axios client for the Agent Portal.
 *
 * It has its own token provider and unauthorized handler so agent sessions
 * cannot authorize customer or admin requests and vice versa.
 */
export const agentHttp = axios.create({
  baseURL: env.apiBaseUrl || undefined,
  timeout: 30000,
  headers: {
    Accept: 'application/json',
  },
});

let agentTokenProvider: () => string | null = () => null;
let agentUnauthorizedHandler: (() => void) | null = null;

export function configureAgentHttpAuth(provider: () => string | null): void {
  agentTokenProvider = provider;
}

export function setAgentUnauthorizedHandler(handler: (() => void) | null): void {
  agentUnauthorizedHandler = handler;
}

agentHttp.interceptors.request.use((config) => {
  const token = agentTokenProvider();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

agentHttp.interceptors.response.use(
  (response) => response,
  (error: unknown) => {
    if (axios.isAxiosError(error) && error.response?.status === 401) {
      const url = error.config?.url ?? '';
      const isCredentialRequest =
        url.startsWith('/auth/token') || url.startsWith('/auth/refresh');
      if (!isCredentialRequest) {
        agentUnauthorizedHandler?.();
      }
    }
    return Promise.reject(error);
  },
);

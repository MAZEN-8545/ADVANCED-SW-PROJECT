import type {
  AgentTopUpRequest,
  TokenRequest,
  TokenResponse,
  TopUpResponse,
} from '@/types/api';
import { createAccountsService } from './accounts';
import { agentHttp } from './agentHttp';
import { createCatalogService } from './catalog';
import { createPaymentsService } from './payments';
import { createWalletService } from './wallet';

/**
 * Backend endpoints accept both customer and agent principals for the wallet,
 * catalog and payment routes. The Agent Portal binds those same contracts to
 * its own HTTP client so agent tokens never leak into customer/admin traffic.
 */
export const agentAuthService = {
  async login(payload: TokenRequest): Promise<TokenResponse> {
    const { data } = await agentHttp.post<TokenResponse>('/auth/token', payload);
    return data;
  },

  async refreshToken(): Promise<TokenResponse> {
    const { data } = await agentHttp.post<TokenResponse>('/auth/refresh');
    return data;
  },
};

export const agentAccountsService = createAccountsService(agentHttp);
export const agentCatalogService = createCatalogService(agentHttp);
export const agentPaymentsService = createPaymentsService(agentHttp);

export const agentWalletService = {
  ...createWalletService(agentHttp),

  async agentCashTopUp(
    payload: AgentTopUpRequest,
    idempotencyKey: string,
  ): Promise<TopUpResponse> {
    const { data } = await agentHttp.post<TopUpResponse>('/wallet/top-ups/agent', payload, {
      headers: { 'Idempotency-Key': idempotencyKey },
    });
    return data;
  },
};

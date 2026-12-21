import type {
  CardTopUpRequest,
  TopUpResponse,
  WalletBalance,
  WalletTransactionsPage,
} from '@/types/api';
import type { AxiosInstance } from 'axios';
import { http } from './http';

export function createWalletService(client: AxiosInstance) {
  return {
    async getBalance(): Promise<WalletBalance> {
      const { data } = await client.get<WalletBalance>('/wallet/balance');
      return data;
    },

    async getTransactions(limit = 20, offset = 0): Promise<WalletTransactionsPage> {
      const { data } = await client.get<WalletTransactionsPage>('/wallet/transactions', {
        params: { limit, offset },
      });
      return data;
    },

    async cardTopUp(payload: CardTopUpRequest, idempotencyKey: string): Promise<TopUpResponse> {
      const { data } = await client.post<TopUpResponse>('/wallet/top-ups/card', payload, {
        headers: { 'Idempotency-Key': idempotencyKey },
      });
      return data;
    },
  };
}

export const walletService = createWalletService(http);

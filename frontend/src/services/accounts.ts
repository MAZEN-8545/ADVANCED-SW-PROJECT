import type { Account, CustomerCreateRequest } from '@/types/api';
import type { AxiosInstance } from 'axios';
import { http } from './http';

export function createAccountsService(client: AxiosInstance) {
  return {
    async createCustomer(payload: CustomerCreateRequest): Promise<Account> {
      const { data } = await client.post<Account>('/accounts/customers', payload);
      return data;
    },

    async getMe(): Promise<Account> {
      const { data } = await client.get<Account>('/accounts/me');
      return data;
    },
  };
}

export const accountsService = createAccountsService(http);

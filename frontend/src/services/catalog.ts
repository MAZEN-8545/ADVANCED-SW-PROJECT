import type { Biller } from '@/types/api';
import type { AxiosInstance } from 'axios';
import { http } from './http';

export function createCatalogService(client: AxiosInstance) {
  return {
    async getBillers(): Promise<Biller[]> {
      const { data } = await client.get<Biller[]>('/catalog/billers');
      return data;
    },
  };
}

export const catalogService = createCatalogService(http);

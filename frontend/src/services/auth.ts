import type { TokenRequest, TokenResponse } from '@/types/api';
import { http } from './http';

export const authService = {
  async issueToken(payload: TokenRequest): Promise<TokenResponse> {
    const { data } = await http.post<TokenResponse>('/auth/token', payload);
    return data;
  },

  async refreshToken(): Promise<TokenResponse> {
    const { data } = await http.post<TokenResponse>('/auth/refresh');
    return data;
  },
};

import type {
  AdminLoginRequest,
  AdminProfile,
  AdminTokenResponse,
  TokenResponse,
} from '@/types/api';
import { adminHttp } from './adminHttp';

export const adminAuthService = {
  async login(payload: AdminLoginRequest): Promise<AdminTokenResponse> {
    const { data } = await adminHttp.post<AdminTokenResponse>('/auth/admin/token', payload);
    return data;
  },

  async refreshToken(): Promise<TokenResponse> {
    const { data } = await adminHttp.post<TokenResponse>('/auth/refresh');
    return data;
  },

  async getProfile(): Promise<AdminProfile> {
    const { data } = await adminHttp.get<AdminProfile>('/auth/admin/me');
    return data;
  },
};

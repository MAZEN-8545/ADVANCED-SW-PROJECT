import type {
  AccountBlockPayload,
  AccountStatusResponse,
  AdminAgent,
  AdminAgentCreateRequest,
  AdminAuditItem,
  AdminCatalogResponse,
  AdminCustomer,
  AdminLimitsResponse,
  AdminOverview,
  AdminPage,
  AdminPaymentDetail,
  AdminPaymentItem,
  AdminProfile,
  AdminRefundItem,
  CatalogBillerDetail,
  CatalogInputFieldDetail,
  CatalogServiceDetail,
  DailyTotals,
  FeePromotion,
  FeeRule,
  FeesRules,
} from '@/types/api';
import { adminHttp } from './adminHttp';

export interface PageParams {
  limit?: number;
  offset?: number;
}

export interface AccountListParams extends PageParams {
  search?: string;
  status?: string;
}

export interface PaymentListParams extends PageParams {
  search?: string;
  status?: string;
  biller_code?: string;
  date_from?: string;
  date_to?: string;
}

export interface RefundListParams extends PageParams {
  search?: string;
  status?: 'pending' | 'approved' | 'all';
}

export interface AuditListParams extends PageParams {
  search?: string;
  action?: string;
  actor_role?: string;
  object_type?: string;
  date_from?: string;
  date_to?: string;
}

function compactParams<T extends object>(params: T): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(params).filter(
      ([, value]) => value !== undefined && value !== null && value !== '',
    ),
  );
}

export const adminService = {
  async getProfile(): Promise<AdminProfile> {
    const { data } = await adminHttp.get<AdminProfile>('/auth/admin/me');
    return data;
  },

  async getOverview(): Promise<AdminOverview> {
    const { data } = await adminHttp.get<AdminOverview>('/api/admin/overview');
    return data;
  },

  async getDailyStats(days: number): Promise<DailyTotals[]> {
    const { data } = await adminHttp.get<DailyTotals[]>('/api/admin/stats/daily', {
      params: { days },
    });
    return data;
  },

  async getCustomers(params: AccountListParams = {}): Promise<AdminPage<AdminCustomer>> {
    const { data } = await adminHttp.get<AdminPage<AdminCustomer>>('/api/admin/customers', {
      params: compactParams(params),
    });
    return data;
  },

  async getAgents(params: AccountListParams = {}): Promise<AdminPage<AdminAgent>> {
    const { data } = await adminHttp.get<AdminPage<AdminAgent>>('/api/admin/agents', {
      params: compactParams(params),
    });
    return data;
  },

  async createAgent(payload: AdminAgentCreateRequest): Promise<AdminAgent> {
    const { data } = await adminHttp.post<AdminAgent>('/accounts/agents', payload);
    return data;
  },

  async blockAccount(
    accountId: string,
    payload: AccountBlockPayload,
  ): Promise<AccountStatusResponse> {
    const { data } = await adminHttp.post<AccountStatusResponse>(
      `/accounts/${encodeURIComponent(accountId)}/block`,
      payload,
    );
    return data;
  },

  async unblockAccount(accountId: string): Promise<AccountStatusResponse> {
    const { data } = await adminHttp.post<AccountStatusResponse>(
      `/accounts/${encodeURIComponent(accountId)}/unblock`,
    );
    return data;
  },

  async getPayments(params: PaymentListParams = {}): Promise<AdminPage<AdminPaymentItem>> {
    const { data } = await adminHttp.get<AdminPage<AdminPaymentItem>>('/api/admin/payments', {
      params: compactParams(params),
    });
    return data;
  },

  async getPaymentDetails(reference: string): Promise<AdminPaymentDetail> {
    const { data } = await adminHttp.get<AdminPaymentDetail>(
      `/api/admin/payments/${encodeURIComponent(reference)}`,
    );
    return data;
  },

  async getRefunds(params: RefundListParams = {}): Promise<AdminPage<AdminRefundItem>> {
    const { data } = await adminHttp.get<AdminPage<AdminRefundItem>>('/api/admin/refunds', {
      params: compactParams(params),
    });
    return data;
  },

  async getSupportRefunds(params: RefundListParams = {}): Promise<AdminPage<AdminRefundItem>> {
    const { data } = await adminHttp.get<AdminPage<AdminRefundItem>>('/api/support/refunds', {
      params: compactParams(params),
    });
    return data;
  },

  async approveRefund(reference: string): Promise<void> {
    await adminHttp.post(
      `/api/support/payments/${encodeURIComponent(reference)}/refund-approval`,
    );
  },

  async getAudit(params: AuditListParams = {}): Promise<AdminPage<AdminAuditItem>> {
    const { data } = await adminHttp.get<AdminPage<AdminAuditItem>>('/api/admin/audit', {
      params: compactParams(params),
    });
    return data;
  },

  async getCatalog(): Promise<AdminCatalogResponse> {
    const { data } = await adminHttp.get<AdminCatalogResponse>('/api/admin/catalog/billers');
    return data;
  },

  async createBiller(payload: {
    code: string;
    name: string;
    category: string;
    integration_style: string | null;
  }): Promise<CatalogBillerDetail> {
    const { data } = await adminHttp.post<CatalogBillerDetail>('/catalog/billers', payload);
    return data;
  },

  async updateBiller(
    code: string,
    payload: { name?: string; category?: string; integration_style?: string | null },
  ): Promise<CatalogBillerDetail> {
    const { data } = await adminHttp.patch<CatalogBillerDetail>(
      `/catalog/billers/${encodeURIComponent(code)}`,
      payload,
    );
    return data;
  },

  async setBillerActive(code: string, active: boolean): Promise<CatalogBillerDetail> {
    const { data } = await adminHttp.put<CatalogBillerDetail>(
      `/catalog/billers/${encodeURIComponent(code)}/active`,
      { active },
    );
    return data;
  },

  async createService(
    billerCode: string,
    payload: {
      public_id: string;
      name: string;
      identifier_field: string;
      min_amount: string;
      max_amount: string;
      customer_sets_amount: boolean;
    },
  ): Promise<CatalogServiceDetail> {
    const { data } = await adminHttp.post<CatalogServiceDetail>(
      `/catalog/billers/${encodeURIComponent(billerCode)}/services`,
      payload,
    );
    return data;
  },

  async updateService(
    publicId: string,
    payload: {
      name?: string;
      identifier_field?: string;
      min_amount?: string;
      max_amount?: string;
      customer_sets_amount?: boolean;
    },
  ): Promise<CatalogServiceDetail> {
    const { data } = await adminHttp.patch<CatalogServiceDetail>(
      `/catalog/services/${encodeURIComponent(publicId)}`,
      payload,
    );
    return data;
  },

  async setServiceActive(publicId: string, active: boolean): Promise<CatalogServiceDetail> {
    const { data } = await adminHttp.put<CatalogServiceDetail>(
      `/catalog/services/${encodeURIComponent(publicId)}/active`,
      { active },
    );
    return data;
  },

  async addInputField(
    publicId: string,
    payload: {
      name: string;
      label: string;
      display_order: number;
      is_required: boolean;
      validation_pattern: string | null;
    },
  ): Promise<CatalogInputFieldDetail> {
    const { data } = await adminHttp.post<CatalogInputFieldDetail>(
      `/catalog/services/${encodeURIComponent(publicId)}/fields`,
      payload,
    );
    return data;
  },

  async updateInputField(
    fieldId: string,
    payload: {
      name?: string;
      label?: string;
      display_order?: number;
      is_required?: boolean;
      validation_pattern?: string | null;
    },
  ): Promise<CatalogInputFieldDetail> {
    const { data } = await adminHttp.patch<CatalogInputFieldDetail>(
      `/catalog/input-fields/${encodeURIComponent(fieldId)}`,
      payload,
    );
    return data;
  },

  async removeInputField(fieldId: string): Promise<void> {
    await adminHttp.delete(`/catalog/input-fields/${encodeURIComponent(fieldId)}`);
  },

  async getFees(): Promise<FeesRules> {
    const { data } = await adminHttp.get<FeesRules>('/api/admin/fees');
    return data;
  },

  async updateFeeRule(key: string, reason: string, rule: FeeRule): Promise<FeesRules> {
    const { data } = await adminHttp.put<FeesRules>(
      `/api/admin/fees/rules/${encodeURIComponent(key)}`,
      { reason, rule },
    );
    return data;
  },

  async updateCommission(reason: string, agentShareOfFee: string): Promise<FeesRules> {
    const { data } = await adminHttp.put<FeesRules>('/api/admin/fees/commission', {
      reason,
      agent_share_of_fee: agentShareOfFee,
    });
    return data;
  },

  async updatePromotion(reason: string, promotion: FeePromotion | null): Promise<FeesRules> {
    const { data } = await adminHttp.put<FeesRules>('/api/admin/fees/promotion', {
      reason,
      promotion,
    });
    return data;
  },

  async getLimits(): Promise<AdminLimitsResponse> {
    const { data } = await adminHttp.get<AdminLimitsResponse>('/api/admin/limits');
    return data;
  },

  async updateDailyLimit(
    level: 'basic' | 'verified',
    reason: string,
    amount: string,
  ): Promise<AdminLimitsResponse> {
    const { data } = await adminHttp.put<AdminLimitsResponse>(
      `/api/admin/limits/daily/${level}`,
      { reason, amount },
    );
    return data;
  },

  async updateSinglePaymentLimits(
    reason: string,
    min: string,
    max: string,
  ): Promise<AdminLimitsResponse> {
    const { data } = await adminHttp.put<AdminLimitsResponse>(
      '/api/admin/limits/single-payment',
      { reason, min, max },
    );
    return data;
  },

  async updateVelocity(
    reason: string,
    velocity: { max_payments: number; window_seconds: number; block_minutes: number },
  ): Promise<AdminLimitsResponse> {
    const { data } = await adminHttp.put<AdminLimitsResponse>('/api/admin/limits/velocity', {
      reason,
      ...velocity,
    });
    return data;
  },

};

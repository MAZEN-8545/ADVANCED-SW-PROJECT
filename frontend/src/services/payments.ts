import type {
  InquiryRequest,
  InquiryResponse,
  Payment,
  PaymentEvent,
  RefundResponse,
} from '@/types/api';
import type { AxiosInstance } from 'axios';
import { http } from './http';

export function createPaymentsService(client: AxiosInstance) {
  return {
    async inquire(payload: InquiryRequest): Promise<InquiryResponse> {
      const { data } = await client.post<InquiryResponse>('/api/payments/inquiries', payload);
      return data;
    },

    async confirmPayment(inquiryReference: string, idempotencyKey: string): Promise<Payment> {
      const { data } = await client.post<Payment>(
        '/api/payments',
        { inquiry_reference: inquiryReference },
        { headers: { 'Idempotency-Key': idempotencyKey } },
      );
      return data;
    },

    async getPayments(limit = 20, offset = 0): Promise<Payment[]> {
      const { data } = await client.get<Payment[]>('/api/payments', {
        params: { limit, offset },
      });
      return data;
    },

    async getPayment(reference: string): Promise<Payment> {
      const { data } = await client.get<Payment>(`/api/payments/${encodeURIComponent(reference)}`);
      return data;
    },

    async getPaymentEvents(
      reference: string,
      limit = 100,
      offset = 0,
    ): Promise<PaymentEvent[]> {
      const { data } = await client.get<PaymentEvent[]>(
        `/api/payments/${encodeURIComponent(reference)}/events`,
        { params: { limit, offset } },
      );
      return data;
    },

    async requestRefund(reference: string, reason: string): Promise<RefundResponse> {
      const { data } = await client.post<RefundResponse>(
        `/api/payments/${encodeURIComponent(reference)}/refund-requests`,
        { reason },
      );
      return data;
    },
  };
}

export const paymentsService = createPaymentsService(http);

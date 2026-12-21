import type { PaymentStatus } from '@/types/api';

export type BadgeTone = 'success' | 'warning' | 'destructive' | 'info' | 'violet' | 'neutral';

export interface PaymentStatusInfo {
  label: string;
  variant: BadgeTone;
  description: string;
  terminal: boolean;
  uncertain: boolean;
}

export const paymentStatusInfo: Record<PaymentStatus, PaymentStatusInfo> = {
  Initiated: {
    label: 'Initiated',
    variant: 'info',
    description: 'The payment has been created and is awaiting processing.',
    terminal: false,
    uncertain: false,
  },
  FundsHeld: {
    label: 'Funds held',
    variant: 'info',
    description: 'Funds are reserved while the payment is submitted to the biller.',
    terminal: false,
    uncertain: false,
  },
  SentToBiller: {
    label: 'Processing',
    variant: 'info',
    description: 'The payment is with the biller and awaiting a final result.',
    terminal: false,
    uncertain: false,
  },
  Completed: {
    label: 'Completed',
    variant: 'success',
    description: 'The biller confirmed the payment successfully.',
    terminal: true,
    uncertain: false,
  },
  Failed: {
    label: 'Failed',
    variant: 'destructive',
    description: 'The payment failed and held funds are being returned to your wallet.',
    terminal: true,
    uncertain: false,
  },
  Unknown: {
    label: 'Pending confirmation',
    variant: 'warning',
    description:
      'The biller response is uncertain. Funds stay held while PayLink checks the status. Do not submit a new payment for this bill.',
    terminal: false,
    uncertain: true,
  },
  Rejected: {
    label: 'Rejected',
    variant: 'destructive',
    description: 'The payment was rejected before any funds were captured.',
    terminal: true,
    uncertain: false,
  },
  Refunded: {
    label: 'Refunded',
    variant: 'violet',
    description: 'The payment failed and the full held amount was returned to your wallet.',
    terminal: true,
    uncertain: false,
  },
};

export function getPaymentStatusInfo(status: PaymentStatus): PaymentStatusInfo {
  return (
    paymentStatusInfo[status] ?? {
      label: status,
      variant: 'neutral',
      description: 'Payment status is not recognized.',
      terminal: false,
      uncertain: false,
    }
  );
}

export function isTerminalStatus(status: PaymentStatus): boolean {
  return getPaymentStatusInfo(status).terminal;
}

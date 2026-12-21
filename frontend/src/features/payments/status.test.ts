import { describe, expect, it } from 'vitest';
import { getPaymentStatusInfo, isTerminalStatus, paymentStatusInfo } from './status';
import type { PaymentStatus } from '@/types/api';

describe('payment status mapping', () => {
  const expectedStatuses: PaymentStatus[] = [
    'Initiated',
    'FundsHeld',
    'SentToBiller',
    'Completed',
    'Failed',
    'Unknown',
    'Rejected',
    'Refunded',
  ];

  it('defines display info for every backend payment status', () => {
    for (const status of expectedStatuses) {
      expect(paymentStatusInfo[status]).toBeDefined();
      expect(paymentStatusInfo[status].label.length).toBeGreaterThan(0);
    }
  });

  it('treats completed, failed, rejected and refunded as terminal', () => {
    expect(isTerminalStatus('Completed')).toBe(true);
    expect(isTerminalStatus('Failed')).toBe(true);
    expect(isTerminalStatus('Rejected')).toBe(true);
    expect(isTerminalStatus('Refunded')).toBe(true);
    expect(isTerminalStatus('Initiated')).toBe(false);
    expect(isTerminalStatus('FundsHeld')).toBe(false);
    expect(isTerminalStatus('SentToBiller')).toBe(false);
  });

  it('marks Unknown as uncertain and non-terminal so users are never told it failed', () => {
    const info = getPaymentStatusInfo('Unknown');
    expect(info.uncertain).toBe(true);
    expect(info.terminal).toBe(false);
    expect(info.description.toLowerCase()).toContain('uncertain');
  });
});

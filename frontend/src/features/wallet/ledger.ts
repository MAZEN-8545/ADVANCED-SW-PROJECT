import type { LedgerEntryType } from '@/types/api';

export function ledgerTypeLabel(type: LedgerEntryType | string): string {
  switch (type) {
    case 'TOP_UP':
      return 'Top-up';
    case 'PAYMENT_HOLD':
      return 'Payment hold';
    case 'HOLD_RELEASE':
      return 'Hold release';
    case 'PAYMENT_CAPTURE':
      return 'Payment capture';
    case 'REFUND':
      return 'Refund';
    case 'FEE_INCOME':
      return 'Fee income';
    case 'COMMISSION_CREDIT':
      return 'Commission credit';
    case 'COMMISSION_DEBIT':
      return 'Commission debit';
    default:
      return type.replaceAll('_', ' ').toLowerCase();
  }
}

export function isCreditEntry(type: LedgerEntryType | string): boolean {
  return type === 'TOP_UP' || type === 'HOLD_RELEASE' || type === 'REFUND' || type === 'COMMISSION_CREDIT';
}

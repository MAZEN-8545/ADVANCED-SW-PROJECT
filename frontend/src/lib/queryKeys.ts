export function createQueryKeys(scope?: string) {
  const prefix = scope ? [scope] : [];

  return {
    account: [...prefix, 'account', 'me'] as const,
    walletRoot: [...prefix, 'wallet'] as const,
    walletBalance: [...prefix, 'wallet', 'balance'] as const,
    walletTransactions: (limit: number, offset: number) =>
      [...prefix, 'wallet', 'transactions', { limit, offset }] as const,
    billers: [...prefix, 'catalog', 'billers'] as const,
    paymentsRoot: [...prefix, 'payments'] as const,
    payments: (limit: number, offset: number) =>
      [...prefix, 'payments', 'history', { limit, offset }] as const,
    payment: (reference: string) => [...prefix, 'payments', 'detail', reference] as const,
    paymentEventsRoot: (reference: string) =>
      [...prefix, 'payments', 'events', reference] as const,
    paymentEvents: (reference: string, limit: number, offset: number) =>
      [...prefix, 'payments', 'events', reference, { limit, offset }] as const,
  };
}

export type QueryKeys = ReturnType<typeof createQueryKeys>;

export const queryKeys = createQueryKeys();

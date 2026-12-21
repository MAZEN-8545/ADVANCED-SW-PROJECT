export const paths = {
  login: '/login',
  register: '/register',
  dashboard: '/',
  wallet: '/wallet',
  payBills: '/pay-bills',
  payments: '/payments',
  paymentDetails: '/payments/:reference',
};

export function paymentDetailsPath(reference: string): string {
  return `/payments/${encodeURIComponent(reference)}`;
}

export const adminPaths = {
  login: '/admin/login',
  dashboard: '/admin',
  customers: '/admin/customers',
  agents: '/admin/agents',
  payments: '/admin/payments',
  paymentDetails: '/admin/payments/:reference',
  refunds: '/admin/refunds',
  supportRefunds: '/admin/support/refunds',
  catalog: '/admin/catalog',
  fees: '/admin/fees',
  limits: '/admin/limits',
  audit: '/admin/audit',
} as const;

export function adminPaymentDetailsPath(reference: string): string {
  return `/admin/payments/${encodeURIComponent(reference)}`;
}

export const agentPaths = {
  login: '/agent/login',
  dashboard: '/agent',
  wallet: '/agent/wallet',
  topUpCash: '/agent/top-up-cash',
  payBills: '/agent/pay-bills',
  payments: '/agent/payments',
  paymentDetails: '/agent/payments/:reference',
} as const;

export function agentPaymentDetailsPath(reference: string): string {
  return `/agent/payments/${encodeURIComponent(reference)}`;
}

export interface PortalPaths {
  payBills: string;
  wallet: string;
  payments: string;
  paymentDetails: (reference: string) => string;
}

export const customerPortalPaths: PortalPaths = {
  payBills: paths.payBills,
  wallet: paths.wallet,
  payments: paths.payments,
  paymentDetails: paymentDetailsPath,
};

export const agentPortalPaths: PortalPaths = {
  payBills: agentPaths.payBills,
  wallet: agentPaths.wallet,
  payments: agentPaths.payments,
  paymentDetails: agentPaymentDetailsPath,
};

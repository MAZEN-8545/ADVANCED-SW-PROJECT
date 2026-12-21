// Types mirror the actual FastAPI/OpenAPI contracts. Monetary fields are decimal
// strings in EGP and must never be converted to floating-point numbers.

export type Role = 'customer' | 'agent' | 'support' | 'admin';

export interface TokenRequest {
  phone_number: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  role: Role | string;
  account_id: string;
}

export type AccountKind = 'CUSTOMER' | 'AGENT' | 'PLATFORM';
export type AccountStatus = 'ACTIVE' | 'BLOCKED';
export type VerificationLevel = 'BASIC' | 'VERIFIED';

export interface Account {
  id: string;
  kind: AccountKind;
  display_name: string;
  phone_number: string | null;
  email: string | null;
  status: AccountStatus;
  block_reason: string | null;
  blocked_until: string | null;
  verification_level: VerificationLevel | null;
  terminal_code?: string | null;
  shop_name?: string | null;
  shop_address?: string | null;
}

export interface CustomerCreateRequest {
  phone_number: string;
  password: string;
  display_name: string;
  email?: string | null;
}

export interface WalletBalance {
  available: string;
  held: string;
  currency: string;
}

export type LedgerEntryType =
  | 'TOP_UP'
  | 'PAYMENT_HOLD'
  | 'HOLD_RELEASE'
  | 'PAYMENT_CAPTURE'
  | 'REFUND'
  | 'FEE_INCOME'
  | 'COMMISSION_CREDIT'
  | 'COMMISSION_DEBIT';

export interface LedgerEntry {
  id: string;
  type: LedgerEntryType;
  available_delta: string;
  held_delta: string;
  reference: string | null;
  description: string;
  created_at: string;
}

export interface WalletTransactionsPage {
  items: LedgerEntry[];
  total: number;
  limit: number;
  offset: number;
}

export type TopUpStatus = 'PENDING' | 'COMPLETED' | 'FAILED';
export type TopUpMethod = 'SIMULATED_CARD' | 'AGENT_CASH';

export interface CardTopUpRequest {
  amount: string;
  card_token: string;
}

export interface AgentTopUpRequest {
  customer_phone_number: string;
  amount: string;
}

export interface TopUpResponse {
  id: string;
  status: TopUpStatus;
  method: TopUpMethod;
  amount: string;
  reference: string;
  failure_reason: string | null;
  ledger_entry_id: string | null;
  created_at: string;
}

export type BillerCategory = 'ELECTRICITY' | 'WATER' | 'MOBILE' | 'INTERNET';

export interface InputField {
  name: string;
  label: string;
  display_order: number;
  is_required: boolean;
  validation_pattern: string | null;
}

export interface CatalogService {
  public_id: string;
  name: string;
  identifier_field: string;
  min_amount: string;
  max_amount: string;
  customer_sets_amount: boolean;
  input_fields: InputField[];
}

export interface Biller {
  code: string;
  name: string;
  category: BillerCategory;
  services: CatalogService[];
}

export interface InquiryRequest {
  service_id: string;
  fields: Record<string, string>;
  amount?: string;
}

export interface InquiryResponse {
  reference: string;
  amount: string;
  fee: string;
  total: string;
  expires_at: string;
  customer_name: string | null;
  currency: string | null;
}

export type PaymentStatus =
  | 'Initiated'
  | 'FundsHeld'
  | 'SentToBiller'
  | 'Completed'
  | 'Failed'
  | 'Unknown'
  | 'Rejected'
  | 'Refunded';

export interface Payment {
  reference: string;
  inquiry_reference: string;
  biller_code: string;
  biller_reference: string | null;
  amount: string;
  fee: string;
  total: string;
  status: PaymentStatus;
  reason: string | null;
  created_at: string;
  updated_at: string;
  query_attempts: number;
  next_query_at: string | null;
}

export interface PaymentEvent {
  kind: string;
  source: string;
  occurred_at: string;
  from_status: PaymentStatus | null;
  to_status: PaymentStatus | null;
  reason: string | null;
}

export interface RefundRequestPayload {
  reason: string;
}

export interface RefundResponse {
  reference: string;
  reason: string;
  requested_at: string;
  approved_at: string | null;
  approved_by: string | null;
  refunded_amount: string | null;
}

// ---- Admin Portal contracts ----

export type AdminRole = 'admin' | 'support';

export interface AdminLoginRequest {
  username: string;
  password: string;
}

export interface AdminTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  role: AdminRole;
  account_id: string;
  username: string;
  display_name: string;
}

export interface AdminProfile {
  id: string;
  username: string;
  display_name: string;
  role: AdminRole;
  active: boolean;
  last_login_at: string | null;
}

export interface AdminOverview {
  total_customers: number;
  total_agents: number;
  total_payments: number;
  successful_payments: number;
  failed_payments: number;
  refunded_payments: number;
  pending_payments: number;
  refunds_pending: number;
  refunds_approved: number;
  total_transaction_value: string;
  fees_earned: string;
  commissions_paid: string;
}

export interface AdminAccountBase {
  id: string;
  kind: AccountKind;
  display_name: string;
  phone_number: string | null;
  email: string | null;
  status: AccountStatus;
  block_reason: string | null;
  blocked_until: string | null;
  verification_level: VerificationLevel | null;
  wallet_available: string;
  wallet_held: string;
}

export type AdminCustomer = AdminAccountBase;

export interface AdminAgent extends AdminAccountBase {
  terminal_code: string | null;
  shop_name: string | null;
  shop_address: string | null;
}

export interface AdminPage<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminPaymentItem {
  reference: string;
  inquiry_reference: string;
  biller_code: string;
  biller_reference: string | null;
  amount: string;
  fee: string;
  total: string;
  status: PaymentStatus;
  reason: string | null;
  created_at: string;
  updated_at: string;
  query_attempts: number;
  next_query_at: string | null;
  payer_id: string;
  payer_name: string | null;
  payer_phone: string | null;
  refund_requested: boolean;
  refund_approved: boolean;
}

export interface AdminRefundItem {
  reference: string;
  reason: string;
  requested_at: string;
  approved_at: string | null;
  approved_by: string | null;
  refunded_amount: string | null;
  payment_total: string;
  payment_status: PaymentStatus;
  biller_code: string;
  payer_id: string;
  payer_name: string | null;
  payer_phone: string | null;
}

export interface AdminAuditItem {
  id: number;
  occurred_at: string;
  actor_id: string | null;
  actor_role: string;
  action: string;
  reason: string | null;
  object_type: string;
  object_id: string;
  details: Record<string, unknown>;
}

export interface AdminPaymentEvent {
  kind: string;
  source: string;
  occurred_at: string;
  from_status: PaymentStatus | null;
  to_status: PaymentStatus | null;
  reason: string | null;
  details: Record<string, unknown>;
}

export interface AdminPaymentAudit {
  occurred_at: string;
  actor_id: string | null;
  actor_role: string;
  action: string;
  reason: string | null;
  details: Record<string, unknown>;
}

export interface AdminPaymentDetail {
  payment: Payment;
  payer_id: string;
  payer_name?: string | null;
  payer_phone?: string | null;
  events: AdminPaymentEvent[];
  ledger_entries: Record<string, unknown>[];
  notifications: Record<string, unknown>[];
  refund: RefundResponse | null;
  audit: AdminPaymentAudit[];
}

export interface DailyTotals {
  day: string;
  timezone: string;
  currency: string;
  payments_count: number;
  payments_value: string;
  fees_earned: string;
  commissions_paid: string;
  failures_by_biller: { biller_code: string; count: number }[];
}

export interface AdminCatalogField {
  id: string;
  name: string;
  label: string;
  display_order: number;
  is_required: boolean;
  validation_pattern: string | null;
}

export interface AdminCatalogService {
  public_id: string;
  name: string;
  identifier_field: string;
  min_amount: string;
  max_amount: string;
  customer_sets_amount: boolean;
  active: boolean;
  fee_rule_configured?: boolean;
  input_fields: AdminCatalogField[];
}

export interface AdminCatalogBiller {
  code: string;
  name: string;
  category: BillerCategory;
  integration_style:
    | 'REST_SYNC'
    | 'SOAP_XML'
    | 'REST_ASYNC_CALLBACK'
    | 'BATCH_FILE'
    | null;
  active: boolean;
  adapter_supported?: boolean;
  services: AdminCatalogService[];
}

export interface AdminCatalogResponse {
  billers: AdminCatalogBiller[];
}

export interface AdminAgentCreateRequest {
  phone_number: string;
  password: string;
  display_name: string;
  email?: string | null;
  terminal_code: string;
  shop_name: string;
  shop_address: string;
}

export interface AccountBlockPayload {
  reason: string;
  blocked_until?: string | null;
}

export interface AccountStatusResponse {
  id: string;
  status: AccountStatus;
  block_reason: string | null;
  blocked_until: string | null;
}

export interface FixedFeeRule {
  type: 'fixed';
  amount: string;
}

export interface PercentageFeeRule {
  type: 'percentage';
  rate: string;
  minimum: string;
  rounding: 'ROUND_HALF_UP';
}

export interface TieredFeeRule {
  type: 'tiered';
  tiers: { up_to?: string | null; above?: string | null; fee: string }[];
}

export type FeeRule = FixedFeeRule | PercentageFeeRule | TieredFeeRule;

export interface FeePromotion {
  biller: string | null;
  start_date: string | null;
  end_date: string | null;
}

export interface FeesRules {
  fees: Record<string, FeeRule>;
  promotion: FeePromotion;
  commission: { agent_share_of_fee: string };
}

export interface AdminLimitsResponse {
  timezone: string;
  limits: {
    daily_payment_limit: Record<string, string>;
    single_payment: { min: string; max: string };
  };
  velocity: {
    max_payments: number;
    window_seconds: number;
    block_minutes: number;
  };
}

export interface CatalogBillerDetail {
  code: string;
  name: string;
  category: BillerCategory;
  integration_style: AdminCatalogBiller['integration_style'];
  active: boolean;
}

export interface CatalogServiceDetail {
  public_id: string;
  name: string;
  identifier_field: string;
  customer_sets_amount: boolean;
  min_amount: string;
  max_amount: string;
  active: boolean;
}

export type CatalogInputFieldDetail = AdminCatalogField;

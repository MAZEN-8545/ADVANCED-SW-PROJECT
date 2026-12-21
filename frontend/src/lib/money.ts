/**
 * Decimal-safe money helpers.
 *
 * The backend speaks decimal strings in EGP (for example "352.50"). We represent
 * amounts as integer minor units (BigInt cents) and never use floating point.
 */

const MONEY_PATTERN = /^(-)?(\d+)(?:\.(\d{1,2}))?$/;
const MAX_INTEGER_DIGITS = 12; // NUMERIC(14,2) -> up to 12 integer digits

export interface MoneyValidationOptions {
  min?: string;
  max?: string;
  allowZero?: boolean;
}

export function parseDecimalToCents(value: string): bigint | null {
  const trimmed = value.trim();
  const match = MONEY_PATTERN.exec(trimmed);
  if (!match) return null;
  const [, sign, whole, fraction = ''] = match;
  if (whole.replace(/^0+(?=\d)/, '').length > MAX_INTEGER_DIGITS) return null;
  const cents = BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0'));
  return sign ? -cents : cents;
}

export function centsToDecimalString(cents: bigint): string {
  const negative = cents < 0n;
  const absolute = negative ? -cents : cents;
  const whole = absolute / 100n;
  const fraction = (absolute % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole.toString()}.${fraction}`;
}

export function isZeroDecimal(value: string): boolean {
  const cents = parseDecimalToCents(value);
  return cents !== null && cents === 0n;
}

export function formatMoney(value: string | null | undefined, currency = 'EGP'): string {
  if (value === null || value === undefined || value.trim() === '') return '—';
  const cents = parseDecimalToCents(value);
  if (cents === null) return `${currency} ${value}`;

  const negative = cents < 0n;
  const absolute = negative ? -cents : cents;
  const whole = absolute / 100n;
  const fraction = (absolute % 100n).toString().padStart(2, '0');
  const grouped = new Intl.NumberFormat('en-US').format(whole);
  return `${negative ? '-' : ''}${currency} ${grouped}.${fraction}`;
}

export function formatSignedMoney(value: string, currency = 'EGP'): string {
  const cents = parseDecimalToCents(value);
  if (cents === null) return formatMoney(value, currency);
  if (cents > 0n) return `+${formatMoney(value, currency)}`;
  return formatMoney(value, currency);
}

export function addMoney(a: string, b: string): string | null {
  const left = parseDecimalToCents(a);
  const right = parseDecimalToCents(b);
  if (left === null || right === null) return null;
  return centsToDecimalString(left + right);
}

export function validateMoneyInput(
  value: string,
  options: MoneyValidationOptions = {},
): string | null {
  const trimmed = value.trim();
  if (!trimmed) return 'Amount is required';
  const cents = parseDecimalToCents(trimmed);
  if (cents === null) {
    return 'Enter a valid amount with up to 2 decimal places';
  }
  if (!options.allowZero && cents <= 0n) {
    return 'Amount must be greater than zero';
  }
  if (options.allowZero && cents < 0n) {
    return 'Amount cannot be negative';
  }
  if (options.min !== undefined) {
    const min = parseDecimalToCents(options.min);
    if (min !== null && cents < min) {
      return `Minimum amount is ${centsToDecimalString(min)}`;
    }
  }
  if (options.max !== undefined) {
    const max = parseDecimalToCents(options.max);
    if (max !== null && cents > max) {
      return `Maximum amount is ${centsToDecimalString(max)}`;
    }
  }
  return null;
}

export function normalizeMoneyInput(value: string): string {
  const cents = parseDecimalToCents(value);
  return cents === null ? value.trim() : centsToDecimalString(cents);
}

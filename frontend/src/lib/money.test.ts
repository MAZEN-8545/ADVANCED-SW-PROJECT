import { describe, expect, it } from 'vitest';
import {
  addMoney,
  centsToDecimalString,
  formatMoney,
  formatSignedMoney,
  isZeroDecimal,
  normalizeMoneyInput,
  parseDecimalToCents,
  validateMoneyInput,
} from './money';

describe('money helpers', () => {
  it('parses decimal strings into exact BigInt cents', () => {
    expect(parseDecimalToCents('123.45')).toBe(12345n);
    expect(parseDecimalToCents('0.1')).toBe(10n);
    expect(parseDecimalToCents('12')).toBe(1200n);
    expect(parseDecimalToCents('12.3')).toBe(1230n);
    expect(parseDecimalToCents('-5.05')).toBe(-505n);
    expect(parseDecimalToCents('0.00')).toBe(0n);
    expect(parseDecimalToCents('999999999999.99')).toBe(99999999999999n);
  });

  it('rejects malformed and out-of-range amounts', () => {
    expect(parseDecimalToCents('')).toBeNull();
    expect(parseDecimalToCents('abc')).toBeNull();
    expect(parseDecimalToCents('1.234')).toBeNull();
    expect(parseDecimalToCents('1,000.00')).toBeNull();
    expect(parseDecimalToCents('1e3')).toBeNull();
    expect(parseDecimalToCents('1234567890123.00')).toBeNull();
  });

  it('adds amounts without floating point drift', () => {
    expect(addMoney('0.1', '0.2')).toBe('0.30');
    expect(addMoney('999.99', '0.01')).toBe('1000.00');
    expect(addMoney('-5.00', '2.50')).toBe('-2.50');
    expect(addMoney('bad', '1.00')).toBeNull();
  });

  it('formats amounts and deltas consistently', () => {
    expect(centsToDecimalString(12345n)).toBe('123.45');
    expect(centsToDecimalString(-5n)).toBe('-0.05');
    expect(formatMoney('1234.5')).toBe('EGP 1,234.50');
    expect(formatMoney('-1234.50')).toBe('-EGP 1,234.50');
    expect(formatMoney('100.00', 'USD')).toBe('USD 100.00');
    expect(formatMoney(undefined)).toBe('—');
    expect(formatSignedMoney('12.30')).toBe('+EGP 12.30');
    expect(formatSignedMoney('-12.30')).toBe('-EGP 12.30');
    expect(isZeroDecimal('0.00')).toBe(true);
    expect(isZeroDecimal('0.01')).toBe(false);
  });

  it('validates user-entered amounts including catalog min/max rules', () => {
    expect(validateMoneyInput('')).toBe('Amount is required');
    expect(validateMoneyInput('0')).toBe('Amount must be greater than zero');
    expect(validateMoneyInput('-1')).toBe('Amount must be greater than zero');
    expect(validateMoneyInput('12.345')).toMatch(/valid amount/i);
    expect(validateMoneyInput('10', { min: '10.00', max: '500.00' })).toBeNull();
    expect(validateMoneyInput('9.99', { min: '10.00' })).toBe('Minimum amount is 10.00');
    expect(validateMoneyInput('500.01', { max: '500.00' })).toBe('Maximum amount is 500.00');
  });

  it('normalizes accepted input to two decimal places', () => {
    expect(normalizeMoneyInput(' 12.3 ')).toBe('12.30');
    expect(normalizeMoneyInput('12')).toBe('12.00');
    expect(normalizeMoneyInput('nope')).toBe('nope');
  });
});

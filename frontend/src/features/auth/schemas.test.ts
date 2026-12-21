import { describe, expect, it } from 'vitest';
import {
  EGYPTIAN_MOBILE_MESSAGE,
  EGYPTIAN_MOBILE_REGEX,
  loginSchema,
  registerSchema,
} from './schemas';

describe('auth schemas', () => {
  it.each(['010', '011', '012', '015'])('accepts valid Egyptian mobile prefix %s', (prefix) => {
    const phone_number = `${prefix}12345678`;
    expect(loginSchema.safeParse({ phone_number, password: 'secret' }).success).toBe(true);
    expect(
      registerSchema.safeParse({
        display_name: 'Mona Hassan',
        phone_number,
        password: 'CorrectHorse1!',
        email: '',
      }).success,
    ).toBe(true);
  });

  it.each([
    ['unsupported 013 prefix', '01312345678'],
    ['unsupported 014 prefix', '01412345678'],
    ['unsupported 016 prefix', '01612345678'],
    ['unsupported 019 prefix', '01912345678'],
    ['missing leading zero', '1012345678'],
    ['ten digits', '0101234567'],
    ['twelve digits', '010123456789'],
    ['twenty digits', '01012345678901234567'],
    ['letters', '0101234ABCD'],
    ['space inside', '010 12345678'],
    ['leading space', ' 01012345678'],
    ['trailing space', '01012345678 '],
    ['plus sign', '+01012345678'],
    ['dash', '010-12345678'],
    ['non-ascii digits', '٠١٠١٢٣٤٥٦٧٨'],
    ['empty', ''],
  ])('rejects invalid phone numbers with the exact message: %s', (_label, phone_number) => {
    const result = loginSchema.safeParse({ phone_number, password: 'secret' });
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error.issues[0]?.message).toBe(EGYPTIAN_MOBILE_MESSAGE);
    }
    expect(EGYPTIAN_MOBILE_REGEX.test(phone_number)).toBe(false);
  });

  it('requires a password for login and never trims it', () => {
    expect(loginSchema.safeParse({ phone_number: '01012345678', password: '' }).success).toBe(
      false,
    );
    expect(loginSchema.safeParse({ phone_number: '01012345678' }).success).toBe(false);
    const parsed = loginSchema.parse({ phone_number: '01012345678', password: ' pass ' });
    expect(parsed.password).toBe(' pass ');
  });

  it('requires a strong enough password for registration and validates phone format', () => {
    const base = {
      display_name: 'Mona Hassan',
      phone_number: '01012345678',
      password: 'CorrectHorse1!',
      email: '',
    };
    expect(registerSchema.safeParse(base).success).toBe(true);
    expect(registerSchema.safeParse({ ...base, password: 'short' }).success).toBe(false);
    expect(registerSchema.safeParse({ ...base, password: 'x'.repeat(129) }).success).toBe(false);
    expect(registerSchema.safeParse({ ...base, phone_number: '010ABC1234' }).success).toBe(false);
    expect(registerSchema.safeParse({ ...base, phone_number: '010 12345678' }).success).toBe(false);
    const invalidPrefix = registerSchema.safeParse({ ...base, phone_number: '01412345678' });
    expect(invalidPrefix.success).toBe(false);
    if (!invalidPrefix.success) {
      expect(invalidPrefix.error.issues[0]?.message).toBe(EGYPTIAN_MOBILE_MESSAGE);
    }
  });
});

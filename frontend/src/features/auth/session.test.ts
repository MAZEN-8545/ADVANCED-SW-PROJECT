import { describe, expect, it } from 'vitest';
import {
  clearSession,
  isSessionValid,
  readSession,
  sessionFromTokenResponse,
  writeSession,
  type AuthSession,
} from './session';

const KEY = 'paylink.session.v1';

function storageMock(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key: string) => data.get(key) ?? null,
    key: (index: number) => Array.from(data.keys())[index] ?? null,
    removeItem: (key: string) => {
      data.delete(key);
    },
    setItem: (key: string, value: string) => {
      data.set(key, value);
    },
  };
}

describe('auth session storage', () => {
  it('derives expiry from token response and accepts customer sessions', () => {
    const session = sessionFromTokenResponse(
      {
        access_token: 'token-value',
        token_type: 'bearer',
        expires_in: 900,
        role: 'customer',
        account_id: 'acc-1',
      },
      1_000,
    );
    expect(session).toEqual({
      accessToken: 'token-value',
      accountId: 'acc-1',
      role: 'customer',
      expiresAt: 901_000,
    });
    expect(isSessionValid(session, 1_500)).toBe(true);
    expect(isSessionValid(session, 901_001)).toBe(false);
  });

  it('stores only the short-lived session in sessionStorage and reads it back', () => {
    const storage = storageMock();
    const session: AuthSession = {
      accessToken: 'abc',
      accountId: 'acc-1',
      role: 'customer',
      expiresAt: Date.now() + 60_000,
    };
    writeSession(session, storage);
    expect(storage.getItem(KEY)).toContain('"accessToken":"abc"');
    expect(readSession(storage)).toEqual(session);
    clearSession(storage);
    expect(readSession(storage)).toBeNull();
  });

  it('clears expired, non-customer and corrupted sessions', () => {
    const storage = storageMock();
    storage.setItem(
      KEY,
      JSON.stringify({ accessToken: 'x', accountId: 'a', role: 'customer', expiresAt: 1 }),
    );
    expect(readSession(storage)).toBeNull();
    expect(storage.getItem(KEY)).toBeNull();

    storage.setItem(
      KEY,
      JSON.stringify({
        accessToken: 'x',
        accountId: 'a',
        role: 'admin',
        expiresAt: Date.now() + 60_000,
      }),
    );
    expect(readSession(storage)).toBeNull();
    expect(storage.getItem(KEY)).toBeNull();

    storage.setItem(KEY, '{not-json');
    expect(readSession(storage)).toBeNull();
  });
});

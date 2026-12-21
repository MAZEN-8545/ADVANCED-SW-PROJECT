import { describe, expect, it } from 'vitest';
import {
  adminSessionFromTokenResponse,
  clearAdminSession,
  isAdminSessionValid,
  readAdminSession,
  refreshAdminSession,
  writeAdminSession,
  type AdminSession,
} from './session';

const ADMIN_KEY = 'paylink.admin.session.v1';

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

describe('admin session storage', () => {
  it('stores staff sessions under a separate admin key', () => {
    const now = Date.now();
    const session = adminSessionFromTokenResponse(
      {
        access_token: 'admin-token',
        token_type: 'bearer',
        expires_in: 900,
        role: 'admin',
        account_id: 'staff-1',
        username: 'ops.admin',
        display_name: 'Ops Admin',
      },
      now,
    );
    expect(session).toEqual({
      accessToken: 'admin-token',
      accountId: 'staff-1',
      username: 'ops.admin',
      displayName: 'Ops Admin',
      role: 'admin',
      expiresAt: now + 900_000,
    });
    const storage = storageMock();
    writeAdminSession(session, storage);
    expect(storage.getItem(ADMIN_KEY)).toContain('"accessToken":"admin-token"');
    expect(storage.getItem('paylink.session.v1')).toBeNull();
    expect(readAdminSession(storage)).toEqual(session);
    clearAdminSession(storage);
    expect(readAdminSession(storage)).toBeNull();
  });

  it('accepts admin and support roles only and clears invalid sessions', () => {
    const storage = storageMock();
    const base: AdminSession = {
      accessToken: 'x',
      accountId: 'staff-1',
      username: 'staff',
      displayName: 'Staff',
      role: 'support',
      expiresAt: Date.now() + 60_000,
    };
    writeAdminSession(base, storage);
    expect(isAdminSessionValid(base)).toBe(true);
    expect(readAdminSession(storage)).toEqual(base);

    storage.setItem(
      ADMIN_KEY,
      JSON.stringify({ ...base, role: 'customer', expiresAt: Date.now() + 60_000 }),
    );
    expect(readAdminSession(storage)).toBeNull();
    expect(storage.getItem(ADMIN_KEY)).toBeNull();

    storage.setItem(ADMIN_KEY, JSON.stringify({ ...base, expiresAt: 1 }));
    expect(readAdminSession(storage)).toBeNull();

    storage.setItem(ADMIN_KEY, '{not-json');
    expect(readAdminSession(storage)).toBeNull();
  });

  it('refuses refresh responses that change account or role', () => {
    const current: AdminSession = {
      accessToken: 'old',
      accountId: 'staff-1',
      username: 'ops.admin',
      displayName: 'Ops Admin',
      role: 'admin',
      expiresAt: 1_000,
    };
    const refreshed = refreshAdminSession(
      current,
      {
        access_token: 'new',
        token_type: 'bearer',
        expires_in: 900,
        role: 'admin',
        account_id: 'staff-1',
      },
      2_000,
    );
    expect(refreshed?.accessToken).toBe('new');
    expect(refreshed?.expiresAt).toBe(902_000);

    expect(
      refreshAdminSession(
        current,
        {
          access_token: 'new',
          token_type: 'bearer',
          expires_in: 900,
          role: 'support',
          account_id: 'staff-1',
        },
        2_000,
      ),
    ).toBeNull();
    expect(
      refreshAdminSession(
        current,
        {
          access_token: 'new',
          token_type: 'bearer',
          expires_in: 900,
          role: 'admin',
          account_id: 'other-staff',
        },
        2_000,
      ),
    ).toBeNull();
  });
});

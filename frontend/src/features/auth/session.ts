import type { TokenResponse } from '@/types/api';

const SESSION_STORAGE_KEY = 'paylink.session.v1';

export interface AuthSession {
  accessToken: string;
  accountId: string;
  role: string;
  expiresAt: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

export function isSessionValid(session: AuthSession | null, now = Date.now()): boolean {
  return Boolean(
    session &&
      session.role === 'customer' &&
      session.accessToken &&
      Number.isFinite(session.expiresAt) &&
      session.expiresAt > now,
  );
}

export function readSession(storage: Storage = window.sessionStorage): AuthSession | null {
  try {
    const raw = storage.getItem(SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return null;
    const session: AuthSession = {
      accessToken: typeof parsed.accessToken === 'string' ? parsed.accessToken : '',
      accountId: typeof parsed.accountId === 'string' ? parsed.accountId : '',
      role: typeof parsed.role === 'string' ? parsed.role : '',
      expiresAt: typeof parsed.expiresAt === 'number' ? parsed.expiresAt : 0,
    };
    if (!isSessionValid(session)) {
      storage.removeItem(SESSION_STORAGE_KEY);
      return null;
    }
    return session;
  } catch {
    storage.removeItem(SESSION_STORAGE_KEY);
    return null;
  }
}

export function writeSession(session: AuthSession, storage: Storage = window.sessionStorage): void {
  storage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session));
}

export function clearSession(storage: Storage = window.sessionStorage): void {
  storage.removeItem(SESSION_STORAGE_KEY);
}

export function sessionFromTokenResponse(
  response: TokenResponse,
  now = Date.now(),
): AuthSession {
  const lifetimeMs = Math.max(0, Number(response.expires_in) || 0) * 1000;
  return {
    accessToken: response.access_token,
    accountId: response.account_id,
    role: response.role,
    expiresAt: now + lifetimeMs,
  };
}

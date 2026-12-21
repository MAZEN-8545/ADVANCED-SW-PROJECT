import type { AdminRole, AdminTokenResponse, TokenResponse } from '@/types/api';

const ADMIN_SESSION_STORAGE_KEY = 'paylink.admin.session.v1';

export interface AdminSession {
  accessToken: string;
  accountId: string;
  username: string;
  displayName: string;
  role: AdminRole;
  expiresAt: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isAdminRole(value: unknown): value is AdminRole {
  return value === 'admin' || value === 'support';
}

export function isAdminSessionValid(
  session: AdminSession | null,
  now = Date.now(),
): boolean {
  return Boolean(
    session &&
      isAdminRole(session.role) &&
      session.accessToken &&
      session.username &&
      session.accountId &&
      Number.isFinite(session.expiresAt) &&
      session.expiresAt > now,
  );
}

export function readAdminSession(
  storage: Storage = window.sessionStorage,
): AdminSession | null {
  try {
    const raw = storage.getItem(ADMIN_SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return null;
    const role = typeof parsed.role === 'string' && isAdminRole(parsed.role) ? parsed.role : null;
    if (!role) {
      storage.removeItem(ADMIN_SESSION_STORAGE_KEY);
      return null;
    }
    const session: AdminSession = {
      accessToken: typeof parsed.accessToken === 'string' ? parsed.accessToken : '',
      accountId: typeof parsed.accountId === 'string' ? parsed.accountId : '',
      username: typeof parsed.username === 'string' ? parsed.username : '',
      displayName: typeof parsed.displayName === 'string' ? parsed.displayName : '',
      role,
      expiresAt: typeof parsed.expiresAt === 'number' ? parsed.expiresAt : 0,
    };
    if (!isAdminSessionValid(session)) {
      storage.removeItem(ADMIN_SESSION_STORAGE_KEY);
      return null;
    }
    return session;
  } catch {
    storage.removeItem(ADMIN_SESSION_STORAGE_KEY);
    return null;
  }
}

export function writeAdminSession(
  session: AdminSession,
  storage: Storage = window.sessionStorage,
): void {
  storage.setItem(ADMIN_SESSION_STORAGE_KEY, JSON.stringify(session));
}

export function clearAdminSession(storage: Storage = window.sessionStorage): void {
  storage.removeItem(ADMIN_SESSION_STORAGE_KEY);
}

export function adminSessionFromTokenResponse(
  response: AdminTokenResponse,
  now = Date.now(),
): AdminSession {
  const lifetimeMs = Math.max(0, Number(response.expires_in) || 0) * 1000;
  return {
    accessToken: response.access_token,
    accountId: response.account_id,
    username: response.username,
    displayName: response.display_name || response.username,
    role: response.role,
    expiresAt: now + lifetimeMs,
  };
}

export function refreshAdminSession(
  current: AdminSession,
  response: TokenResponse,
  now = Date.now(),
): AdminSession | null {
  if (response.account_id !== current.accountId) return null;
  if (!isAdminRole(response.role) || response.role !== current.role) return null;
  const lifetimeMs = Math.max(0, Number(response.expires_in) || 0) * 1000;
  return {
    ...current,
    accessToken: response.access_token,
    expiresAt: now + lifetimeMs,
  };
}

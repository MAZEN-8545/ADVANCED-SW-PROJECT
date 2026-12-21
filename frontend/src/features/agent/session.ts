import type { TokenResponse } from '@/types/api';

const AGENT_SESSION_STORAGE_KEY = 'paylink.agent.session.v1';

export interface AgentSession {
  accessToken: string;
  accountId: string;
  role: 'agent';
  expiresAt: number;
}

export function isAgentSessionValid(session: AgentSession | null, now = Date.now()): boolean {
  return Boolean(
    session &&
      session.role === 'agent' &&
      session.accessToken &&
      session.accountId &&
      Number.isFinite(session.expiresAt) &&
      session.expiresAt > now,
  );
}

export function readAgentSession(
  storage: Storage = window.sessionStorage,
): AgentSession | null {
  try {
    const raw = storage.getItem(AGENT_SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null) {
      storage.removeItem(AGENT_SESSION_STORAGE_KEY);
      return null;
    }
    const record = parsed as Record<string, unknown>;
    const session: AgentSession = {
      accessToken: typeof record.accessToken === 'string' ? record.accessToken : '',
      accountId: typeof record.accountId === 'string' ? record.accountId : '',
      role: 'agent',
      expiresAt: typeof record.expiresAt === 'number' ? record.expiresAt : 0,
    };
    if (record.role !== 'agent' || !isAgentSessionValid(session)) {
      storage.removeItem(AGENT_SESSION_STORAGE_KEY);
      return null;
    }
    return session;
  } catch {
    storage.removeItem(AGENT_SESSION_STORAGE_KEY);
    return null;
  }
}

export function writeAgentSession(
  session: AgentSession,
  storage: Storage = window.sessionStorage,
): void {
  storage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify(session));
}

export function clearAgentSession(storage: Storage = window.sessionStorage): void {
  storage.removeItem(AGENT_SESSION_STORAGE_KEY);
}

export function agentSessionFromTokenResponse(
  response: TokenResponse,
  now = Date.now(),
): AgentSession {
  const lifetimeMs = Math.max(0, Number(response.expires_in) || 0) * 1000;
  return {
    accessToken: response.access_token,
    accountId: response.account_id,
    role: 'agent',
    expiresAt: now + lifetimeMs,
  };
}

export function refreshAgentSession(
  current: AgentSession,
  response: TokenResponse,
  now = Date.now(),
): AgentSession | null {
  if (response.account_id !== current.accountId) return null;
  if (response.role !== 'agent') return null;
  const lifetimeMs = Math.max(0, Number(response.expires_in) || 0) * 1000;
  return {
    ...current,
    accessToken: response.access_token,
    expiresAt: now + lifetimeMs,
  };
}

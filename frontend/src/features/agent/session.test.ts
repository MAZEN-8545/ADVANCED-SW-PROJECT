import { describe, expect, it } from 'vitest';
import {
  agentSessionFromTokenResponse,
  clearAgentSession,
  isAgentSessionValid,
  readAgentSession,
  refreshAgentSession,
  writeAgentSession,
  type AgentSession,
} from './session';

const AGENT_KEY = 'paylink.agent.session.v1';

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

describe('agent session storage', () => {
  it('stores agent sessions under a separate agent key', () => {
    const now = Date.now();
    const session = agentSessionFromTokenResponse(
      {
        access_token: 'agent-token',
        token_type: 'bearer',
        expires_in: 900,
        role: 'agent',
        account_id: 'agent-1',
      },
      now,
    );
    expect(session).toEqual({
      accessToken: 'agent-token',
      accountId: 'agent-1',
      role: 'agent',
      expiresAt: now + 900_000,
    });
    const storage = storageMock();
    writeAgentSession(session, storage);
    expect(storage.getItem(AGENT_KEY)).toContain('"accessToken":"agent-token"');
    expect(storage.getItem('paylink.session.v1')).toBeNull();
    expect(storage.getItem('paylink.admin.session.v1')).toBeNull();
    expect(readAgentSession(storage)).toEqual(session);
    clearAgentSession(storage);
    expect(readAgentSession(storage)).toBeNull();
  });

  it('accepts agent sessions only and clears invalid sessions', () => {
    const storage = storageMock();
    const base: AgentSession = {
      accessToken: 'x',
      accountId: 'agent-1',
      role: 'agent',
      expiresAt: Date.now() + 60_000,
    };
    writeAgentSession(base, storage);
    expect(isAgentSessionValid(base)).toBe(true);
    expect(readAgentSession(storage)).toEqual(base);

    storage.setItem(
      AGENT_KEY,
      JSON.stringify({ ...base, role: 'customer', expiresAt: Date.now() + 60_000 }),
    );
    expect(readAgentSession(storage)).toBeNull();
    expect(storage.getItem(AGENT_KEY)).toBeNull();

    storage.setItem(AGENT_KEY, JSON.stringify({ ...base, expiresAt: 1 }));
    expect(readAgentSession(storage)).toBeNull();

    storage.setItem(AGENT_KEY, '{not-json');
    expect(readAgentSession(storage)).toBeNull();
  });

  it('refuses refresh responses that change account or role', () => {
    const current: AgentSession = {
      accessToken: 'old',
      accountId: 'agent-1',
      role: 'agent',
      expiresAt: 1_000,
    };
    const refreshed = refreshAgentSession(
      current,
      {
        access_token: 'new',
        token_type: 'bearer',
        expires_in: 900,
        role: 'agent',
        account_id: 'agent-1',
      },
      2_000,
    );
    expect(refreshed?.accessToken).toBe('new');
    expect(refreshed?.expiresAt).toBe(902_000);

    expect(
      refreshAgentSession(
        current,
        {
          access_token: 'new',
          token_type: 'bearer',
          expires_in: 900,
          role: 'customer',
          account_id: 'agent-1',
        },
        2_000,
      ),
    ).toBeNull();
    expect(
      refreshAgentSession(
        current,
        {
          access_token: 'new',
          token_type: 'bearer',
          expires_in: 900,
          role: 'agent',
          account_id: 'other-agent',
        },
        2_000,
      ),
    ).toBeNull();
  });
});

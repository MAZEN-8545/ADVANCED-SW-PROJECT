import { AxiosError, type AxiosResponse } from 'axios';
import { afterEach, describe, expect, it } from 'vitest';
import {
  agentHttp,
  configureAgentHttpAuth,
  setAgentUnauthorizedHandler,
} from '@/services/agentHttp';
import { configureAdminHttpAuth, adminHttp } from '@/services/adminHttp';
import { configureHttpAuth, http } from '@/services/http';

function captureAdapter(captured: { authorization?: unknown }) {
  return async (config: { headers?: Record<string, unknown> }) => {
    captured.authorization = config.headers?.Authorization;
    return {
      data: {},
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    } as AxiosResponse;
  };
}

describe('agent HTTP client isolation', () => {
  afterEach(() => {
    configureHttpAuth(() => null);
    configureAdminHttpAuth(() => null);
    configureAgentHttpAuth(() => null);
    setAgentUnauthorizedHandler(null);
    http.defaults.adapter = undefined;
    adminHttp.defaults.adapter = undefined;
    agentHttp.defaults.adapter = undefined;
  });

  it('keeps customer, admin and agent bearer tokens isolated', async () => {
    configureHttpAuth(() => 'customer-token');
    configureAdminHttpAuth(() => 'admin-token');
    configureAgentHttpAuth(() => 'agent-token');
    const customerCapture: { authorization?: unknown } = {};
    const adminCapture: { authorization?: unknown } = {};
    const agentCapture: { authorization?: unknown } = {};
    http.defaults.adapter = captureAdapter(customerCapture) as never;
    adminHttp.defaults.adapter = captureAdapter(adminCapture) as never;
    agentHttp.defaults.adapter = captureAdapter(agentCapture) as never;

    await http.get('/accounts/me');
    await adminHttp.get('/api/admin/overview');
    await agentHttp.get('/wallet/balance');

    expect(customerCapture.authorization).toBe('Bearer customer-token');
    expect(adminCapture.authorization).toBe('Bearer admin-token');
    expect(agentCapture.authorization).toBe('Bearer agent-token');
  });

  it('fires the agent unauthorized handler only for non-credential agent requests', async () => {
    let unauthorized = 0;
    setAgentUnauthorizedHandler(() => {
      unauthorized += 1;
    });
    agentHttp.defaults.adapter = (async (config: { headers?: Record<string, unknown> }) => {
      throw new AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config as never, undefined, {
        status: 401,
        statusText: 'Unauthorized',
        headers: {},
        config,
        data: { detail: 'invalid credentials' },
      } as AxiosResponse);
    }) as never;

    await expect(agentHttp.post('/auth/token', {})).rejects.toBeInstanceOf(AxiosError);
    await expect(agentHttp.post('/auth/refresh', {})).rejects.toBeInstanceOf(AxiosError);
    expect(unauthorized).toBe(0);
    await expect(agentHttp.get('/wallet/balance')).rejects.toBeInstanceOf(AxiosError);
    expect(unauthorized).toBe(1);
  });
});

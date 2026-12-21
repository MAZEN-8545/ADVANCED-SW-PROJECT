import { AxiosError, type AxiosResponse } from 'axios';
import { afterEach, describe, expect, it } from 'vitest';
import { adminHttp, configureAdminHttpAuth, setAdminUnauthorizedHandler } from '@/services/adminHttp';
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

describe('separate HTTP clients', () => {
  afterEach(() => {
    configureHttpAuth(() => null);
    configureAdminHttpAuth(() => null);
    setAdminUnauthorizedHandler(null);
    adminHttp.defaults.adapter = undefined;
    http.defaults.adapter = undefined;
  });

  it('keeps customer and admin bearer tokens isolated', async () => {
    configureHttpAuth(() => 'customer-token');
    configureAdminHttpAuth(() => 'admin-token');
    const customerCapture: { authorization?: unknown } = {};
    const adminCapture: { authorization?: unknown } = {};
    http.defaults.adapter = captureAdapter(customerCapture) as never;
    adminHttp.defaults.adapter = captureAdapter(adminCapture) as never;

    await http.get('/accounts/me');
    await adminHttp.get('/api/admin/overview');

    expect(customerCapture.authorization).toBe('Bearer customer-token');
    expect(adminCapture.authorization).toBe('Bearer admin-token');
  });

  it('fires the admin unauthorized handler only for non-credential admin requests', async () => {
    let unauthorized = 0;
    setAdminUnauthorizedHandler(() => {
      unauthorized += 1;
    });
    adminHttp.defaults.adapter = (async (config: { headers?: Record<string, unknown> }) => {
      throw new AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config as never, undefined, {
        status: 401,
        statusText: 'Unauthorized',
        headers: {},
        config,
        data: { detail: 'invalid credentials' },
      } as AxiosResponse);
    }) as never;

    await expect(adminHttp.post('/auth/admin/token', {})).rejects.toBeInstanceOf(AxiosError);
    expect(unauthorized).toBe(0);
    await expect(adminHttp.get('/api/admin/overview')).rejects.toBeInstanceOf(AxiosError);
    expect(unauthorized).toBe(1);
  });
});

import { AxiosError, AxiosHeaders, type AxiosResponse } from 'axios';
import { describe, expect, it } from 'vitest';
import { normalizeApiError } from './apiError';

function axiosErrorWithResponse(status: number, data: unknown): AxiosError {
  const response = {
    status,
    statusText: '',
    data,
    headers: {},
    config: { headers: new AxiosHeaders() },
  } as AxiosResponse;
  return new AxiosError('Request failed', 'ERR_BAD_RESPONSE', undefined, undefined, response);
}

describe('normalizeApiError', () => {
  it('uses string FastAPI detail messages', () => {
    const result = normalizeApiError(
      axiosErrorWithResponse(409, { detail: 'Inquiry expired or bill amount changed' }),
    );
    expect(result.status).toBe(409);
    expect(result.message).toBe('Inquiry expired or bill amount changed');
    expect(result.isUncertain).toBe(false);
  });

  it('formats FastAPI validation detail arrays', () => {
    const result = normalizeApiError(
      axiosErrorWithResponse(422, {
        detail: [
          { loc: ['body', 'fields', 'meter_number'], msg: 'invalid format' },
          { loc: ['body', 'amount'], msg: 'must be positive' },
        ],
      }),
    );
    expect(result.status).toBe(422);
    expect(result.message).toBe('fields.meter_number: invalid format. amount: must be positive');
    expect(result.isUncertain).toBe(false);
  });

  it('falls back to status-specific messages when detail is missing or non-string', () => {
    expect(normalizeApiError(axiosErrorWithResponse(403, {})).message).toBe(
      'You do not have permission to perform this action.',
    );
    expect(normalizeApiError(axiosErrorWithResponse(402, { detail: 123 })).message).toBe(
      'The card was declined.',
    );
  });

  it('marks timeouts and network failures as uncertain', () => {
    const timeout = normalizeApiError(new AxiosError('timeout of 30000ms exceeded', 'ECONNABORTED'));
    expect(timeout.isTimeout).toBe(true);
    expect(timeout.isUncertain).toBe(true);
    expect(timeout.status).toBeNull();

    const network = normalizeApiError(new AxiosError('Network Error', 'ERR_NETWORK'));
    expect(network.isNetworkError).toBe(true);
    expect(network.isUncertain).toBe(true);
  });

  it('marks 5xx responses as uncertain but 4xx as definite', () => {
    expect(normalizeApiError(axiosErrorWithResponse(502, { detail: 'biller unavailable' })).isUncertain).toBe(true);
    expect(normalizeApiError(axiosErrorWithResponse(504, { detail: 'inquiry timeout' })).isUncertain).toBe(true);
    expect(normalizeApiError(axiosErrorWithResponse(400, { detail: 'bad request' })).isUncertain).toBe(false);
    expect(normalizeApiError(axiosErrorWithResponse(422, { detail: [] })).isUncertain).toBe(false);
  });

  it('handles plain errors and unknown values', () => {
    const plain = normalizeApiError(new Error('This portal is for customer accounts only.'));
    expect(plain.message).toBe('This portal is for customer accounts only.');
    expect(plain.isUncertain).toBe(false);
    expect(normalizeApiError('nope').message).toBe('Something went wrong. Please try again.');
  });
});

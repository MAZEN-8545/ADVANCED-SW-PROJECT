import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { useIdempotencyKey } from './useIdempotencyKey';

describe('useIdempotencyKey', () => {
  it('keeps the same key for an identical payload so retries are safe', () => {
    const { result, rerender } = renderHook(({ signature }) => useIdempotencyKey(signature), {
      initialProps: { signature: 'inquiry-1' },
    });
    const first = result.current;
    expect(first.length).toBeGreaterThan(0);

    rerender({ signature: 'inquiry-1' });
    expect(result.current).toBe(first);
  });

  it('creates a new key when the payload changes', () => {
    const { result, rerender } = renderHook(({ signature }) => useIdempotencyKey(signature), {
      initialProps: { signature: 'inquiry-1' },
    });
    const first = result.current;

    rerender({ signature: 'inquiry-2' });
    expect(result.current).not.toBe(first);
    expect(result.current.length).toBeGreaterThan(0);
  });
});

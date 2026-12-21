import { useRef } from 'react';

export function createIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes);
  } else {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

/**
 * Returns a stable idempotency key for a request signature. Retries of the exact same
 * payload reuse the key; editing the payload creates a new intent and a new key.
 */
export function useIdempotencyKey(signature: string): string {
  const ref = useRef<{ signature: string; key: string } | null>(null);
  if (!ref.current || ref.current.signature !== signature) {
    ref.current = { signature, key: createIdempotencyKey() };
  }
  return ref.current.key;
}

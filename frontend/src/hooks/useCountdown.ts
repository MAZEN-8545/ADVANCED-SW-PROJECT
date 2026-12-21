import { useEffect, useState } from 'react';

function secondsUntil(iso: string): number {
  const target = new Date(iso).getTime();
  if (Number.isNaN(target)) return 0;
  return Math.max(0, Math.ceil((target - Date.now()) / 1000));
}

export function useCountdown(expiresAt: string | null | undefined): number {
  const [remaining, setRemaining] = useState(() => (expiresAt ? secondsUntil(expiresAt) : 0));

  useEffect(() => {
    if (!expiresAt) {
      setRemaining(0);
      return;
    }
    setRemaining(secondsUntil(expiresAt));
    const timer = window.setInterval(() => {
      setRemaining(secondsUntil(expiresAt));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [expiresAt]);

  return remaining;
}

export function formatCountdown(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${seconds.toString().padStart(2, '0')}`;
}

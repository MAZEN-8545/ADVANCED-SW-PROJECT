import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { normalizeApiError } from '@/lib/apiError';
import { adminAuthService } from '@/services/adminAuth';
import { configureAdminHttpAuth, setAdminUnauthorizedHandler } from '@/services/adminHttp';
import { adminPaths } from '@/routes/paths';
import type { AdminTokenResponse } from '@/types/api';
import {
  adminSessionFromTokenResponse,
  clearAdminSession,
  isAdminSessionValid,
  readAdminSession,
  refreshAdminSession,
  writeAdminSession,
  type AdminSession,
} from './session';

interface AdminAuthContextValue {
  session: AdminSession | null;
  isAuthenticated: boolean;
  signIn: (response: AdminTokenResponse) => void;
  signOut: (reason?: string) => void;
}

const AdminAuthContext = createContext<AdminAuthContextValue | null>(null);

export function AdminAuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<AdminSession | null>(() => readAdminSession());
  const sessionRef = useRef<AdminSession | null>(session);
  const refreshingRef = useRef(false);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const applySession = useCallback((next: AdminSession | null) => {
    sessionRef.current = next;
    setSession(next);
    if (next) {
      writeAdminSession(next);
    } else {
      clearAdminSession();
    }
  }, []);

  const endSession = useCallback(
    (reason?: string) => {
      applySession(null);
      queryClient.clear();
      navigate(adminPaths.login, { replace: true, state: reason ? { reason } : null });
    },
    [applySession, navigate, queryClient],
  );

  // Keep the admin Axios client bound to the admin session token synchronously during
  // render so child queries never fire with a stale or missing provider.
  configureAdminHttpAuth(() => sessionRef.current?.accessToken ?? null);

  useEffect(() => {
    setAdminUnauthorizedHandler(() => {
      if (sessionRef.current) {
        endSession('Your admin session has expired. Please sign in again.');
      }
    });
    return () => {
      setAdminUnauthorizedHandler(null);
    };
  }, [endSession]);

  useEffect(
    () => () => {
      configureAdminHttpAuth(() => null);
    },
    [],
  );

  useEffect(() => {
    if (session && !isAdminSessionValid(session)) {
      endSession('Your admin session has expired. Please sign in again.');
    }
  }, [session, endSession]);

  useEffect(() => {
    if (!session) return;
    let cancelled = false;

    const maybeRefresh = async () => {
      const current = sessionRef.current;
      if (!current || cancelled) return;
      const remaining = current.expiresAt - Date.now();
      if (remaining <= 0) {
        endSession('Your admin session has expired. Please sign in again.');
        return;
      }
      if (remaining > 60_000 || refreshingRef.current) return;
      refreshingRef.current = true;
      try {
        const refreshed = await adminAuthService.refreshToken();
        if (cancelled) return;
        const next = refreshAdminSession(current, refreshed);
        if (!next) {
          endSession('Your admin session is no longer valid. Please sign in again.');
          return;
        }
        applySession(next);
      } catch (error) {
        const normalized = normalizeApiError(error);
        if (normalized.status === 401 || normalized.status === 403) {
          endSession('Your admin session has expired. Please sign in again.');
        }
      } finally {
        refreshingRef.current = false;
      }
    };

    const timer = window.setInterval(() => {
      void maybeRefresh();
    }, 15_000);
    void maybeRefresh();

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
    // Re-arm only when a session is established; the ref holds the latest token.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [Boolean(session), applySession, endSession]);

  const signIn = useCallback(
    (response: AdminTokenResponse) => {
      if (response.role !== 'admin' && response.role !== 'support') {
        throw new Error('This portal is for authorized PayLink staff only.');
      }
      const next = adminSessionFromTokenResponse(response);
      if (!isAdminSessionValid(next)) {
        throw new Error('The admin session token is already expired. Please try again.');
      }
      queryClient.clear();
      applySession(next);
    },
    [applySession, queryClient],
  );

  const signOut = useCallback(
    (reason?: string) => {
      endSession(reason);
    },
    [endSession],
  );

  const value = useMemo<AdminAuthContextValue>(
    () => ({
      session,
      isAuthenticated: isAdminSessionValid(session),
      signIn,
      signOut,
    }),
    [session, signIn, signOut],
  );

  return <AdminAuthContext.Provider value={value}>{children}</AdminAuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAdminAuth(): AdminAuthContextValue {
  const context = useContext(AdminAuthContext);
  if (!context) {
    throw new Error('useAdminAuth must be used inside AdminAuthProvider');
  }
  return context;
}

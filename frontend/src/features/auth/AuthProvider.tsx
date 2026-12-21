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
import { authService } from '@/services/auth';
import { configureHttpAuth, setUnauthorizedHandler } from '@/services/http';
import type { TokenResponse } from '@/types/api';
import {
  clearSession,
  isSessionValid,
  readSession,
  sessionFromTokenResponse,
  writeSession,
  type AuthSession,
} from './session';

interface AuthContextValue {
  session: AuthSession | null;
  isAuthenticated: boolean;
  signIn: (response: TokenResponse) => void;
  signOut: (reason?: string) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<AuthSession | null>(() => readSession());
  const sessionRef = useRef<AuthSession | null>(session);
  const refreshingRef = useRef(false);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const applySession = useCallback((next: AuthSession | null) => {
    sessionRef.current = next;
    setSession(next);
    if (next) {
      writeSession(next);
    } else {
      clearSession();
    }
  }, []);

  const endSession = useCallback(
    (reason?: string) => {
      applySession(null);
      queryClient.clear();
      navigate('/login', { replace: true, state: reason ? { reason } : null });
    },
    [applySession, navigate, queryClient],
  );

  // Keep the Axios client pointed at the latest token without logging it.
  useEffect(() => {
    configureHttpAuth(() => sessionRef.current?.accessToken ?? null);
    setUnauthorizedHandler(() => {
      if (sessionRef.current) {
        endSession('Your session has expired. Please sign in again.');
      }
    });
    return () => {
      setUnauthorizedHandler(null);
    };
  }, [endSession]);

  // Drop sessions that expired while the tab was closed.
  useEffect(() => {
    if (session && !isSessionValid(session)) {
      endSession('Your session has expired. Please sign in again.');
    }
  }, [session, endSession]);

  // Renew a valid token shortly before expiry using POST /auth/refresh.
  useEffect(() => {
    if (!session) return;
    let cancelled = false;

    const maybeRefresh = async () => {
      const current = sessionRef.current;
      if (!current || cancelled) return;
      const remaining = current.expiresAt - Date.now();
      if (remaining <= 0) {
        endSession('Your session has expired. Please sign in again.');
        return;
      }
      if (remaining > 60_000 || refreshingRef.current) return;
      refreshingRef.current = true;
      try {
        const refreshed = await authService.refreshToken();
        if (cancelled) return;
        if (refreshed.role !== 'customer' || refreshed.account_id !== current.accountId) {
          endSession('Your session is no longer valid. Please sign in again.');
          return;
        }
        applySession(sessionFromTokenResponse(refreshed));
      } catch (error) {
        const normalized = normalizeApiError(error);
        if (normalized.status === 401 || normalized.status === 403) {
          endSession('Your session has expired. Please sign in again.');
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
    // Re-arm only when a session is established; the ref always holds the latest token.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [Boolean(session), applySession, endSession]);

  const signIn = useCallback(
    (response: TokenResponse) => {
      if (response.role !== 'customer') {
        throw new Error('This portal is for customer accounts only.');
      }
      const next = sessionFromTokenResponse(response);
      if (!isSessionValid(next)) {
        throw new Error('The session token is already expired. Please try again.');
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

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      isAuthenticated: isSessionValid(session),
      signIn,
      signOut,
    }),
    [session, signIn, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return context;
}

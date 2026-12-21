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
import { agentAuthService } from '@/services/agent';
import {
  configureAgentHttpAuth,
  setAgentUnauthorizedHandler,
} from '@/services/agentHttp';
import { agentPaths } from '@/routes/paths';
import type { TokenResponse } from '@/types/api';
import {
  agentSessionFromTokenResponse,
  clearAgentSession,
  isAgentSessionValid,
  readAgentSession,
  refreshAgentSession,
  writeAgentSession,
  type AgentSession,
} from './session';

interface AgentAuthContextValue {
  session: AgentSession | null;
  isAuthenticated: boolean;
  signIn: (response: TokenResponse) => void;
  signOut: (reason?: string) => void;
}

const AgentAuthContext = createContext<AgentAuthContextValue | null>(null);

export function AgentAuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<AgentSession | null>(() => readAgentSession());
  const sessionRef = useRef<AgentSession | null>(session);
  const refreshingRef = useRef(false);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const applySession = useCallback((next: AgentSession | null) => {
    sessionRef.current = next;
    setSession(next);
    if (next) {
      writeAgentSession(next);
    } else {
      clearAgentSession();
    }
  }, []);

  const endSession = useCallback(
    (reason?: string) => {
      applySession(null);
      queryClient.clear();
      navigate(agentPaths.login, { replace: true, state: reason ? { reason } : null });
    },
    [applySession, navigate, queryClient],
  );

  // Bind the agent HTTP client synchronously during render so queries never run
  // with a stale token or another portal's credentials.
  configureAgentHttpAuth(() => sessionRef.current?.accessToken ?? null);

  useEffect(() => {
    setAgentUnauthorizedHandler(() => {
      if (sessionRef.current) {
        endSession('Your agent session has expired. Please sign in again.');
      }
    });
    return () => {
      setAgentUnauthorizedHandler(null);
    };
  }, [endSession]);

  useEffect(
    () => () => {
      configureAgentHttpAuth(() => null);
    },
    [],
  );

  useEffect(() => {
    if (session && !isAgentSessionValid(session)) {
      endSession('Your agent session has expired. Please sign in again.');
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
        endSession('Your agent session has expired. Please sign in again.');
        return;
      }
      if (remaining > 60_000 || refreshingRef.current) return;
      refreshingRef.current = true;
      try {
        const refreshed = await agentAuthService.refreshToken();
        if (cancelled) return;
        const next = refreshAgentSession(current, refreshed);
        if (!next) {
          endSession('Your agent session is no longer valid. Please sign in again.');
          return;
        }
        applySession(next);
      } catch (error) {
        const normalized = normalizeApiError(error);
        if (normalized.status === 401 || normalized.status === 403) {
          endSession('Your agent session has expired. Please sign in again.');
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
      if (response.role !== 'agent') {
        throw new Error('This portal is for agent accounts only.');
      }
      const next = agentSessionFromTokenResponse(response);
      if (!isAgentSessionValid(next)) {
        throw new Error('The agent session token is already expired. Please try again.');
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

  const value = useMemo<AgentAuthContextValue>(
    () => ({
      session,
      isAuthenticated: isAgentSessionValid(session),
      signIn,
      signOut,
    }),
    [session, signIn, signOut],
  );

  return <AgentAuthContext.Provider value={value}>{children}</AgentAuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAgentAuth(): AgentAuthContextValue {
  const context = useContext(AgentAuthContext);
  if (!context) {
    throw new Error('useAgentAuth must be used inside AgentAuthProvider');
  }
  return context;
}

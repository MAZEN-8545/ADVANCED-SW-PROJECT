import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { PortalQueryScopeProvider } from '@/lib/portalQuery';
import { agentPaths } from '@/routes/paths';
import { useAgentAuth } from './AgentAuthProvider';

export function AgentProtectedRoute() {
  const { isAuthenticated, session } = useAgentAuth();
  const location = useLocation();

  if (!isAuthenticated || !session || session.role !== 'agent') {
    const from = `${location.pathname}${location.search}`;
    return <Navigate to={agentPaths.login} replace state={{ from }} />;
  }

  return (
    <PortalQueryScopeProvider scope="agent">
      <Outlet />
    </PortalQueryScopeProvider>
  );
}

export function AgentGuestRoute() {
  const { isAuthenticated, session } = useAgentAuth();
  const location = useLocation();

  if (isAuthenticated && session) {
    const state = location.state as { from?: string } | null;
    const from =
      state?.from &&
      state.from.startsWith('/agent') &&
      !state.from.startsWith(agentPaths.login)
        ? state.from
        : agentPaths.dashboard;
    return <Navigate to={from} replace />;
  }

  return <Outlet />;
}

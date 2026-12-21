import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { adminPaths } from '@/routes/paths';
import { useAdminAuth } from './AdminAuthProvider';

export function AdminProtectedRoute() {
  const { isAuthenticated, session } = useAdminAuth();
  const location = useLocation();

  if (!isAuthenticated || !session || (session.role !== 'admin' && session.role !== 'support')) {
    const from = `${location.pathname}${location.search}`;
    return <Navigate to={adminPaths.login} replace state={{ from }} />;
  }

  return <Outlet />;
}

export function AdminOnlyRoute() {
  const { session } = useAdminAuth();
  if (session?.role !== 'admin') {
    return <Navigate to={adminPaths.supportRefunds} replace />;
  }
  return <Outlet />;
}

export function SupportOnlyRoute() {
  const { session } = useAdminAuth();
  if (session?.role !== 'support') {
    return <Navigate to={adminPaths.dashboard} replace />;
  }
  return <Outlet />;
}

export function AdminGuestRoute() {
  const { isAuthenticated, session } = useAdminAuth();
  const location = useLocation();
  if (isAuthenticated && session) {
    const state = location.state as { from?: string } | null;
    const from =
      state?.from && state.from.startsWith('/admin') && !state.from.startsWith(adminPaths.login)
        ? state.from
        : null;
    if (session.role === 'support') {
      return <Navigate to={adminPaths.supportRefunds} replace />;
    }
    return <Navigate to={from ?? adminPaths.dashboard} replace />;
  }
  return <Outlet />;
}

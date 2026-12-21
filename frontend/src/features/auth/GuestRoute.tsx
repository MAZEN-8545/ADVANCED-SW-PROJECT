import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from './AuthProvider';

interface LocationState {
  from?: string;
}

export function GuestRoute() {
  const { isAuthenticated } = useAuth();
  const location = useLocation();

  if (isAuthenticated) {
    const state = location.state as LocationState | null;
    const target =
      state?.from && state.from.startsWith('/') && !state.from.startsWith('/login')
        ? state.from
        : '/';
    return <Navigate to={target} replace />;
  }

  return <Outlet />;
}

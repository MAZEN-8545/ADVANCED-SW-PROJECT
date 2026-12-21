import {
  createContext,
  useContext,
  useMemo,
  type ReactNode,
} from 'react';
import { createQueryKeys, type QueryKeys } from './queryKeys';

const PortalQueryScopeContext = createContext<string | undefined>(undefined);

export function PortalQueryScopeProvider({
  scope,
  children,
}: {
  scope: string;
  children: ReactNode;
}) {
  return (
    <PortalQueryScopeContext.Provider value={scope}>{children}</PortalQueryScopeContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useQueryKeys(): QueryKeys {
  const scope = useContext(PortalQueryScopeContext);
  return useMemo(() => createQueryKeys(scope), [scope]);
}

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
import { X } from 'lucide-react';
import { Alert, AlertDescription } from '@/components/ui/alert';

type ToastTone = 'success' | 'error' | 'info';

interface AdminToast {
  id: number;
  tone: ToastTone;
  message: string;
}

interface AdminToastContextValue {
  notify: (message: string, tone?: ToastTone) => void;
}

const AdminToastContext = createContext<AdminToastContextValue | null>(null);

export function AdminToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<AdminToast[]>([]);
  const nextId = useRef(1);
  const timers = useRef(new Map<number, number>());

  const dismiss = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timers.current.delete(id);
    }
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const notify = useCallback(
    (message: string, tone: ToastTone = 'success') => {
      const id = nextId.current;
      nextId.current += 1;
      setToasts((current) => [...current, { id, tone, message }]);
      const timer = window.setTimeout(() => dismiss(id), 6000);
      timers.current.set(id, timer);
    },
    [dismiss],
  );

  useEffect(
    () => () => {
      timers.current.forEach((timer) => window.clearTimeout(timer));
      timers.current.clear();
    },
    [],
  );

  const value = useMemo<AdminToastContextValue>(() => ({ notify }), [notify]);

  return (
    <AdminToastContext.Provider value={value}>
      {children}
      <div
        className="pointer-events-none fixed end-4 top-4 z-[100] flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2"
        aria-live="polite"
        aria-atomic="false"
      >
        {toasts.map((toast) => (
          <Alert
            key={toast.id}
            variant={toast.tone === 'error' ? 'destructive' : toast.tone}
            className="pointer-events-auto bg-card pe-10 shadow-lg"
          >
            <AlertDescription className="break-words">{toast.message}</AlertDescription>
            <button
              type="button"
              className="absolute end-2 top-2 inline-flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
              aria-label="Dismiss notification"
              onClick={() => dismiss(toast.id)}
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </Alert>
        ))}
      </div>
    </AdminToastContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAdminToast(): AdminToastContextValue {
  const context = useContext(AdminToastContext);
  if (!context) {
    throw new Error('useAdminToast must be used inside AdminToastProvider');
  }
  return context;
}

import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { ArrowRight, Eye, EyeOff, Lock, ShieldCheck, User } from 'lucide-react';
import { BrandMark } from '@/components/common/Brand';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useAdminAuth } from '@/features/admin/AdminAuthProvider';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { adminAuthService } from '@/services/adminAuth';
import { adminPaths, paths } from '@/routes/paths';

interface LoginLocationState {
  from?: string;
  reason?: string;
}

export function AdminLoginPage() {
  useDocumentTitle('Admin sign in');
  const navigate = useNavigate();
  const location = useLocation();
  const { signIn } = useAdminAuth();
  const state = (location.state as LoginLocationState | null) ?? null;
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (payload: { username: string; password: string }) =>
      adminAuthService.login(payload),
    onSuccess: (response) => {
      signIn(response);
      const from = state?.from;
      const safeFrom =
        from && from.startsWith('/admin') && !from.startsWith(adminPaths.login) ? from : null;
      if (response.role === 'support') {
        navigate(adminPaths.supportRefunds, { replace: true });
        return;
      }
      navigate(safeFrom ?? adminPaths.dashboard, { replace: true });
    },
  });

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!username.trim() || !password) {
      setValidationError('Username and password are required.');
      return;
    }
    setValidationError(null);
    mutation.mutate({ username: username.trim(), password });
  };

  const error = mutation.error ? normalizeApiError(mutation.error) : null;
  const errorMessage =
    validationError ??
    (error
      ? error.status === 401
        ? 'Incorrect username or password. Check your staff credentials and try again.'
        : error.message
      : null);

  return (
    <div className="min-h-screen bg-slate-950">
      <div className="grid min-h-screen lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]">
        <aside className="relative hidden overflow-hidden p-10 text-white lg:flex lg:flex-col lg:justify-between">
          <div
            className="pointer-events-none absolute -end-24 -top-24 size-96 rounded-full bg-indigo-500/20 blur-3xl"
            aria-hidden="true"
          />
          <div
            className="pointer-events-none absolute -bottom-32 -start-20 size-96 rounded-full bg-emerald-400/10 blur-3xl"
            aria-hidden="true"
          />
          <div className="relative flex items-center gap-2.5">
            <BrandMark />
            <span className="flex flex-col leading-tight">
              <span className="text-lg font-bold tracking-tight">PayLink</span>
              <span className="text-[11px] font-medium text-indigo-300">Admin Portal</span>
            </span>
          </div>
          <div className="relative max-w-lg space-y-4">
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-indigo-300">
              Staff access only
            </p>
            <h1 className="text-4xl font-bold leading-tight tracking-tight">
              Operate PayLink with audited controls.
            </h1>
            <p className="text-base leading-relaxed text-slate-300">
              Monitor customers, agents, payments, refunds, billers and business rules from a
              dedicated staff console. Every sensitive action is authorized by the backend and
              recorded in the audit log.
            </p>
            <div className="flex items-start gap-3 rounded-xl border border-white/10 bg-white/5 p-4">
              <ShieldCheck className="mt-0.5 size-5 shrink-0 text-emerald-300" aria-hidden="true" />
              <p className="text-sm leading-relaxed text-slate-300">
                Staff accounts are provisioned by an operator. There is no public admin
                registration and customer accounts cannot sign in here.
              </p>
            </div>
          </div>
          <p className="relative text-xs text-slate-500">
            Admin sessions are kept separately from the customer portal.
          </p>
        </aside>

        <main className="flex min-h-screen items-center justify-center bg-background px-5 py-10 sm:px-8">
          <div className="w-full max-w-md animate-fade-in">
            <div className="mb-6 flex items-center gap-2.5 lg:hidden">
              <BrandMark />
              <span className="flex flex-col leading-tight">
                <span className="text-lg font-bold tracking-tight">PayLink</span>
                <span className="text-[11px] font-medium text-muted-foreground">Admin Portal</span>
              </span>
            </div>
            <Card className="border-border/70 shadow-lg shadow-slate-900/5">
              <CardHeader className="space-y-1.5">
                <CardTitle className="text-2xl">Admin Portal sign in</CardTitle>
                <CardDescription>
                  Sign in with your provisioned staff username and password.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {state?.reason ? (
                  <Alert variant="info" className="mb-5">
                    <AlertDescription>{state.reason}</AlertDescription>
                  </Alert>
                ) : null}
                {errorMessage ? (
                  <Alert variant="destructive" className="mb-5">
                    <AlertDescription>{errorMessage}</AlertDescription>
                  </Alert>
                ) : null}
                <form className="space-y-5" onSubmit={submit} noValidate>
                  <div className="space-y-2">
                    <Label htmlFor="admin-username">Username</Label>
                    <div className="relative">
                      <User
                        className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                        aria-hidden="true"
                      />
                      <Input
                        id="admin-username"
                        autoComplete="username"
                        placeholder="staff.username"
                        className="ps-9"
                        value={username}
                        onChange={(event) => setUsername(event.target.value)}
                        disabled={mutation.isPending}
                      />
                    </div>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="admin-password">Password</Label>
                    <div className="relative">
                      <Lock
                        className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                        aria-hidden="true"
                      />
                      <Input
                        id="admin-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="current-password"
                        placeholder="Your password"
                        className="ps-9 pe-11"
                        value={password}
                        onChange={(event) => setPassword(event.target.value)}
                        disabled={mutation.isPending}
                      />
                      <button
                        type="button"
                        className="absolute end-1 top-1/2 inline-flex size-8 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30"
                        onClick={() => setShowPassword((visible) => !visible)}
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                        aria-pressed={showPassword}
                      >
                        {showPassword ? (
                          <EyeOff aria-hidden="true" />
                        ) : (
                          <Eye aria-hidden="true" />
                        )}
                      </button>
                    </div>
                  </div>
                  <Button
                    type="submit"
                    className="w-full"
                    size="lg"
                    loading={mutation.isPending}
                  >
                    {mutation.isPending ? 'Signing in…' : 'Sign in to Admin Portal'}
                    {!mutation.isPending ? <ArrowRight aria-hidden="true" /> : null}
                  </Button>
                </form>
              </CardContent>
              <CardFooter className="flex flex-col items-stretch gap-2 border-t border-border/70 pt-5 text-sm">
                <p className="text-center text-xs leading-relaxed text-muted-foreground">
                  No public admin registration. Ask an operator to provision your staff account.
                </p>
                <p className="text-center text-muted-foreground">
                  Customer?{' '}
                  <Link
                    to={paths.login}
                    className="font-semibold text-primary underline-offset-4 hover:underline"
                  >
                    Go to customer sign in
                  </Link>
                </p>
              </CardFooter>
            </Card>
          </div>
        </main>
      </div>
    </div>
  );
}

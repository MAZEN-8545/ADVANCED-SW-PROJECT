import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { ArrowRight, Eye, EyeOff, Lock, Phone, ShieldCheck, Store } from 'lucide-react';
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
import { useAgentAuth } from '@/features/agent/AgentAuthProvider';
import { loginSchema, type LoginFormValues } from '@/features/auth/schemas';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { agentAuthService } from '@/services/agent';
import { adminPaths, agentPaths, paths } from '@/routes/paths';

interface LoginLocationState {
  from?: string;
  reason?: string;
}

export function AgentLoginPage() {
  useDocumentTitle('Agent sign in');
  const navigate = useNavigate();
  const location = useLocation();
  const { signIn } = useAgentAuth();
  const state = (location.state as LoginLocationState | null) ?? null;
  const [showPassword, setShowPassword] = useState(false);
  const [roleError, setRoleError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { phone_number: '', password: '' },
  });

  const mutation = useMutation({
    mutationFn: (values: LoginFormValues) =>
      agentAuthService.login({
        phone_number: values.phone_number,
        password: values.password,
      }),
    onMutate: () => {
      setRoleError(null);
    },
    onSuccess: (response) => {
      if (response.role !== 'agent') {
        setRoleError('This portal is for agent accounts only.');
        return;
      }
      try {
        signIn(response);
      } catch (error) {
        setRoleError(
          error instanceof Error ? error.message : 'Could not start your agent session.',
        );
        return;
      }
      const from = state?.from;
      const safeFrom =
        from && from.startsWith('/agent') && !from.startsWith(agentPaths.login) ? from : null;
      navigate(safeFrom ?? agentPaths.dashboard, { replace: true });
    },
  });

  const error = mutation.error ? normalizeApiError(mutation.error) : null;
  const errorMessage =
    roleError ??
    (error
      ? error.status === 401
        ? 'Incorrect phone number or password. Check your agent credentials and try again.'
        : error.message
      : null);

  return (
    <div className="min-h-screen bg-slate-950">
      <div className="grid min-h-screen lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]">
        <aside className="relative hidden overflow-hidden p-10 text-white lg:flex lg:flex-col lg:justify-between">
          <div
            className="pointer-events-none absolute -end-24 -top-24 size-96 rounded-full bg-teal-500/20 blur-3xl"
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
              <span className="text-[11px] font-medium text-teal-300">Agent Portal</span>
            </span>
          </div>
          <div className="relative max-w-lg space-y-4">
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-teal-300">
              Shop agents only
            </p>
            <h1 className="text-4xl font-bold leading-tight tracking-tight">
              Top up customers and pay bills from your shop terminal.
            </h1>
            <p className="text-base leading-relaxed text-slate-300">
              Use your agent wallet to credit customers with cash, pay bills on their behalf and
              earn commission on completed payments. Every movement is ledger-backed and audited.
            </p>
            <div className="flex items-start gap-3 rounded-xl border border-white/10 bg-white/5 p-4">
              <Store className="mt-0.5 size-5 shrink-0 text-teal-300" aria-hidden="true" />
              <p className="text-sm leading-relaxed text-slate-300">
                Agent accounts are created by an administrator. Customer and staff credentials
                cannot sign in here.
              </p>
            </div>
          </div>
          <p className="relative flex items-center gap-2 text-xs text-slate-500">
            <ShieldCheck className="size-4 text-emerald-300" aria-hidden="true" />
            Agent sessions are kept separately from the customer and admin portals.
          </p>
        </aside>

        <main className="flex min-h-screen items-center justify-center bg-background px-5 py-10 sm:px-8">
          <div className="w-full max-w-md animate-fade-in">
            <div className="mb-6 flex items-center gap-2.5 lg:hidden">
              <BrandMark />
              <span className="flex flex-col leading-tight">
                <span className="text-lg font-bold tracking-tight">PayLink</span>
                <span className="text-[11px] font-medium text-muted-foreground">Agent Portal</span>
              </span>
            </div>
            <Card className="border-border/70 shadow-lg shadow-slate-900/5">
              <CardHeader className="space-y-1.5">
                <CardTitle className="text-2xl">Agent Portal sign in</CardTitle>
                <CardDescription>
                  Sign in with your registered agent phone number and password.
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
                <form
                  className="space-y-5"
                  onSubmit={handleSubmit((values) => mutation.mutate(values))}
                  noValidate
                >
                  <div className="space-y-2">
                    <Label htmlFor="agent-phone">Phone number</Label>
                    <div className="relative">
                      <Phone
                        className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                        aria-hidden="true"
                      />
                      <Input
                        id="agent-phone"
                        type="tel"
                        inputMode="tel"
                        autoComplete="tel"
                        placeholder="01112345678"
                        className="ps-9"
                        disabled={mutation.isPending}
                        aria-invalid={Boolean(errors.phone_number)}
                        aria-describedby={
                          errors.phone_number ? 'agent-phone-error' : 'agent-phone-hint'
                        }
                        {...register('phone_number')}
                      />
                    </div>
                    {errors.phone_number ? (
                      <p id="agent-phone-error" className="text-sm text-destructive">
                        {errors.phone_number.message}
                      </p>
                    ) : (
                      <p id="agent-phone-hint" className="text-xs text-muted-foreground">
                        11 digits starting with 010, 011, 012, or 015.
                      </p>
                    )}
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="agent-password">Password</Label>
                    <div className="relative">
                      <Lock
                        className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                        aria-hidden="true"
                      />
                      <Input
                        id="agent-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="current-password"
                        placeholder="Your password"
                        className="ps-9 pe-11"
                        disabled={mutation.isPending}
                        aria-invalid={Boolean(errors.password)}
                        aria-describedby={errors.password ? 'agent-password-error' : undefined}
                        {...register('password')}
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
                    {errors.password ? (
                      <p id="agent-password-error" className="text-sm text-destructive">
                        {errors.password.message}
                      </p>
                    ) : null}
                  </div>

                  <Button
                    type="submit"
                    className="w-full"
                    size="lg"
                    loading={mutation.isPending}
                  >
                    {mutation.isPending ? 'Signing in…' : 'Sign in to Agent Portal'}
                    {!mutation.isPending ? <ArrowRight aria-hidden="true" /> : null}
                  </Button>
                </form>
              </CardContent>
              <CardFooter className="flex flex-col items-stretch gap-2 border-t border-border/70 pt-5 text-sm">
                <p className="text-center text-xs leading-relaxed text-muted-foreground">
                  No agent self-registration. Ask a PayLink administrator to create your agent
                  account.
                </p>
                <p className="text-center text-muted-foreground">
                  Customer?{' '}
                  <Link
                    to={paths.login}
                    className="font-semibold text-primary underline-offset-4 hover:underline"
                  >
                    Customer sign in
                  </Link>
                  {' · '}
                  <Link
                    to={adminPaths.login}
                    className="font-semibold text-primary underline-offset-4 hover:underline"
                  >
                    Admin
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

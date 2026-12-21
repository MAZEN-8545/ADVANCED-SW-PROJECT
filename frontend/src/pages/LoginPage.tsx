import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { ArrowRight, Eye, EyeOff, Info, Lock, Phone } from 'lucide-react';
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
import { AuthLayout } from '@/layouts/AuthLayout';
import { useAuth } from '@/features/auth/AuthProvider';
import { loginSchema, type LoginFormValues } from '@/features/auth/schemas';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { authService } from '@/services/auth';
import { paths } from '@/routes/paths';

interface LoginLocationState {
  from?: string;
  reason?: string;
}

export function LoginPage() {
  useDocumentTitle('Sign in');
  const navigate = useNavigate();
  const location = useLocation();
  const { signIn } = useAuth();
  const state = (location.state as LoginLocationState | null) ?? null;
  const [showPassword, setShowPassword] = useState(false);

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
      authService.issueToken({ phone_number: values.phone_number, password: values.password }),
    onSuccess: (response) => {
      if (response.role !== 'customer') {
        return;
      }
      signIn(response);
      const target =
        state?.from && state.from.startsWith('/') && !state.from.startsWith('/login')
          ? state.from
          : paths.dashboard;
      navigate(target, { replace: true });
    },
  });

  const error = mutation.error ? normalizeApiError(mutation.error) : null;
  const roleError =
    mutation.data && mutation.data.role !== 'customer'
      ? 'This portal is for customer accounts only. Please use the appropriate PayLink channel.'
      : null;

  const errorMessage =
    roleError ??
    (error
      ? error.status === 401
        ? 'Incorrect phone number or password. Check your details and try again.'
        : error.message
      : null);

  return (
    <AuthLayout>
      <Card className="border-border/70 shadow-lg shadow-slate-900/5">
        <CardHeader className="space-y-1.5">
          <CardTitle className="text-2xl">Welcome back</CardTitle>
          <CardDescription>
            Sign in with your registered phone number and password.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {state?.reason ? (
            <Alert variant="info" className="mb-5">
              <Info />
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
              <Label htmlFor="phone_number">Phone number</Label>
              <div className="relative">
                <Phone
                  className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  id="phone_number"
                  type="tel"
                  inputMode="tel"
                  autoComplete="tel"
                  placeholder="01012345678"
                  className="ps-9"
                  aria-invalid={Boolean(errors.phone_number)}
                  aria-describedby={errors.phone_number ? 'phone_number-error' : 'phone_number-hint'}
                  {...register('phone_number')}
                />
              </div>
              {errors.phone_number ? (
                <p id="phone_number-error" className="text-sm text-destructive">
                  {errors.phone_number.message}
                </p>
              ) : (
                <p id="phone_number-hint" className="text-xs text-muted-foreground">
                  11 digits starting with 010, 011, 012, or 015.
                </p>
              )}
            </div>

            <div className="space-y-2">
              <Label htmlFor="password">Password</Label>
              <div className="relative">
                <Lock
                  className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  id="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  placeholder="Your password"
                  className="ps-9 pe-11"
                  aria-invalid={Boolean(errors.password)}
                  aria-describedby={errors.password ? 'password-error' : undefined}
                  {...register('password')}
                />
                <button
                  type="button"
                  className="absolute end-1 top-1/2 inline-flex size-8 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30"
                  onClick={() => setShowPassword((visible) => !visible)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  aria-pressed={showPassword}
                >
                  {showPassword ? <EyeOff aria-hidden="true" /> : <Eye aria-hidden="true" />}
                </button>
              </div>
              {errors.password ? (
                <p id="password-error" className="text-sm text-destructive">
                  {errors.password.message}
                </p>
              ) : null}
            </div>

            <Button type="submit" className="w-full" size="lg" loading={mutation.isPending}>
              {mutation.isPending ? 'Signing in…' : 'Sign in securely'}
              {!mutation.isPending ? <ArrowRight aria-hidden="true" /> : null}
            </Button>
          </form>
        </CardContent>
        <CardFooter className="flex flex-col items-stretch gap-3 border-t border-border/70 pt-5 text-sm">
          <p className="text-center text-muted-foreground">
            New to PayLink?{' '}
            <Link
              to={paths.register}
              className="font-semibold text-primary underline-offset-4 hover:underline"
            >
              Create a customer account
            </Link>
          </p>
          <p className="text-center text-xs leading-relaxed text-muted-foreground">
            Your password is sent only to PayLink to sign in and is never stored in this
            browser. Your short-lived session token is kept only in this tab.
          </p>
        </CardFooter>
      </Card>
    </AuthLayout>
  );
}

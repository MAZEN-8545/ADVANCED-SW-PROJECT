import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { ArrowRight, Eye, EyeOff, Lock } from 'lucide-react';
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
import { registerSchema, type RegisterFormValues } from '@/features/auth/schemas';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { accountsService } from '@/services/accounts';
import { authService } from '@/services/auth';
import { paths } from '@/routes/paths';

export function RegisterPage() {
  useDocumentTitle('Create account');
  const navigate = useNavigate();
  const { signIn } = useAuth();
  const [showPassword, setShowPassword] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: { display_name: '', phone_number: '', password: '', email: '' },
  });

  const mutation = useMutation({
    mutationFn: async (values: RegisterFormValues) => {
      const email = values.email.trim();
      await accountsService.createCustomer({
        display_name: values.display_name.trim(),
        phone_number: values.phone_number,
        password: values.password,
        ...(email ? { email } : {}),
      });
      return authService.issueToken({
        phone_number: values.phone_number,
        password: values.password,
      });
    },
    onSuccess: (response) => {
      if (response.role !== 'customer') return;
      signIn(response);
      navigate(paths.dashboard, { replace: true });
    },
  });

  const error = mutation.error ? normalizeApiError(mutation.error) : null;

  return (
    <AuthLayout>
      <Card className="border-border/70 shadow-lg shadow-slate-900/5">
        <CardHeader className="space-y-1.5">
          <CardTitle className="text-2xl">Create your account</CardTitle>
          <CardDescription>
            Register with your phone number and a password to open a PayLink wallet and start
            paying bills.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error ? (
            <Alert variant="destructive" className="mb-5">
              <AlertDescription>
                {error.status === 409
                  ? 'This phone number is already registered. Sign in instead or use another number.'
                  : error.message}
              </AlertDescription>
            </Alert>
          ) : null}

          <form
            className="space-y-4"
            onSubmit={handleSubmit((values) => mutation.mutate(values))}
            noValidate
          >
            <div className="space-y-2">
              <Label htmlFor="display_name">Full name</Label>
              <Input
                id="display_name"
                autoComplete="name"
                placeholder="Your full name"
                aria-invalid={Boolean(errors.display_name)}
                aria-describedby={errors.display_name ? 'display_name-error' : undefined}
                {...register('display_name')}
              />
              {errors.display_name ? (
                <p id="display_name-error" className="text-sm text-destructive">
                  {errors.display_name.message}
                </p>
              ) : null}
            </div>

            <div className="space-y-2">
              <Label htmlFor="phone_number">Phone number</Label>
              <Input
                id="phone_number"
                type="tel"
                inputMode="tel"
                autoComplete="tel"
                placeholder="01012345678"
                aria-invalid={Boolean(errors.phone_number)}
                aria-describedby={
                  errors.phone_number ? 'phone_number-error' : 'phone_number-hint'
                }
                {...register('phone_number')}
              />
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
                  autoComplete="new-password"
                  placeholder="At least 8 characters"
                  className="ps-9 pe-11"
                  aria-invalid={Boolean(errors.password)}
                  aria-describedby={errors.password ? 'password-error' : 'password-hint'}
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
              ) : (
                <p id="password-hint" className="text-xs text-muted-foreground">
                  Use at least 8 characters. Our server stores only a salted hash.
                </p>
              )}
            </div>

            <div className="space-y-2">
              <Label htmlFor="email">
                Email <span className="font-normal text-muted-foreground">(optional)</span>
              </Label>
              <Input
                id="email"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                aria-invalid={Boolean(errors.email)}
                aria-describedby={errors.email ? 'email-error' : undefined}
                {...register('email')}
              />
              {errors.email ? (
                <p id="email-error" className="text-sm text-destructive">
                  {errors.email.message}
                </p>
              ) : null}
            </div>

            <Button type="submit" className="w-full" size="lg" loading={mutation.isPending}>
              {mutation.isPending ? 'Creating account…' : 'Create account'}
              {!mutation.isPending ? <ArrowRight aria-hidden="true" /> : null}
            </Button>
          </form>
        </CardContent>
        <CardFooter className="flex flex-col items-stretch gap-2 border-t border-border/70 pt-5 text-sm">
          <p className="text-center text-muted-foreground">
            Already have an account?{' '}
            <Link
              to={paths.login}
              className="font-semibold text-primary underline-offset-4 hover:underline"
            >
              Sign in
            </Link>
          </p>
        </CardFooter>
      </Card>
    </AuthLayout>
  );
}

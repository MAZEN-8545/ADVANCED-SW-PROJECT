import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { Banknote, CheckCircle2, Info, XCircle } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  EGYPTIAN_MOBILE_MESSAGE,
  EGYPTIAN_MOBILE_REGEX,
} from '@/features/auth/schemas';
import { useIdempotencyKey } from '@/hooks/useIdempotencyKey';
import { normalizeApiError } from '@/lib/apiError';
import { formatMoney, normalizeMoneyInput, validateMoneyInput } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { agentWalletService } from '@/services/agent';
import type { TopUpResponse } from '@/types/api';

const cashTopUpSchema = z.object({
  customer_phone_number: z
    .string()
    .trim()
    .regex(EGYPTIAN_MOBILE_REGEX, EGYPTIAN_MOBILE_MESSAGE),
  amount: z.string().superRefine((value, ctx) => {
    const error = validateMoneyInput(value);
    if (error) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, message: error });
    }
  }),
});

type CashTopUpFormValues = z.infer<typeof cashTopUpSchema>;

export function CashTopUpForm({ currency = 'EGP' }: { currency?: string }) {
  const queryClient = useQueryClient();
  const queryKeys = useQueryKeys();
  const [lastResult, setLastResult] = useState<TopUpResponse | null>(null);

  const {
    register,
    handleSubmit,
    watch,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<CashTopUpFormValues>({
    resolver: zodResolver(cashTopUpSchema),
    defaultValues: { customer_phone_number: '', amount: '' },
  });

  const phone = watch('customer_phone_number');
  const amount = watch('amount');
  const idempotencyKey = useIdempotencyKey(`${phone.trim()}|${amount.trim()}`);

  const mutation = useMutation({
    mutationFn: (values: CashTopUpFormValues) =>
      agentWalletService.agentCashTopUp(
        {
          customer_phone_number: values.customer_phone_number.trim(),
          amount: normalizeMoneyInput(values.amount),
        },
        idempotencyKey,
      ),
    onMutate: () => {
      setLastResult(null);
    },
    onSuccess: (result) => {
      setLastResult(result);
      reset({ customer_phone_number: '', amount: '' });
      void queryClient.invalidateQueries({ queryKey: queryKeys.walletRoot });
    },
  });

  const error = mutation.error ? normalizeApiError(mutation.error) : null;

  const submit = handleSubmit((values) => {
    if (mutation.isPending) return;
    mutation.mutate(values);
  });

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <span className="flex size-8 items-center justify-center rounded-lg bg-teal-50 text-teal-700">
            <Banknote className="size-4" aria-hidden="true" />
          </span>
          <CardTitle>Top up a customer with cash</CardTitle>
        </div>
        <CardDescription>
          Credit a registered customer&apos;s wallet by phone number. The same amount is debited
          from your agent wallet.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {lastResult ? (
          <Alert
            variant={lastResult.status === 'COMPLETED' ? 'success' : 'warning'}
            className="animate-fade-in"
          >
            <CheckCircle2 />
            <AlertTitle>
              {lastResult.status === 'COMPLETED'
                ? 'Customer top-up completed'
                : `Customer top-up ${lastResult.status.toLowerCase()}`}
            </AlertTitle>
            <AlertDescription>
              <p>
                {lastResult.status === 'COMPLETED'
                  ? `${formatMoney(lastResult.amount, currency)} was credited to the customer and debited from your agent wallet.`
                  : `Current status: ${lastResult.status.toLowerCase()}.`}{' '}
                Reference: <span className="font-mono text-xs">{lastResult.reference}</span>
              </p>
            </AlertDescription>
          </Alert>
        ) : null}

        {error ? (
          <Alert
            variant={error.isUncertain ? 'warning' : 'destructive'}
            className="animate-fade-in"
          >
            <XCircle />
            <AlertTitle>
              {error.isUncertain ? 'Top-up result is uncertain' : 'Top-up not completed'}
            </AlertTitle>
            <AlertDescription>
              <p>{error.message}</p>
              {error.isUncertain ? (
                <p className="mt-1 text-xs">
                  Keep the customer phone and amount unchanged and submit again: the same
                  idempotency key is reused, so a completed top-up is never applied twice.
                </p>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}

        <form className="space-y-4" onSubmit={submit} noValidate>
          <div className="space-y-2">
            <Label htmlFor="cash-customer-phone">Customer phone number</Label>
            <Input
              id="cash-customer-phone"
              type="tel"
              inputMode="tel"
              autoComplete="off"
              placeholder="01012345678"
              disabled={mutation.isPending}
              aria-invalid={Boolean(errors.customer_phone_number)}
              aria-describedby={
                errors.customer_phone_number
                  ? 'cash-customer-phone-error'
                  : 'cash-customer-phone-hint'
              }
              {...register('customer_phone_number')}
            />
            {errors.customer_phone_number ? (
              <p id="cash-customer-phone-error" className="text-sm text-destructive">
                {errors.customer_phone_number.message}
              </p>
            ) : (
              <p id="cash-customer-phone-hint" className="text-xs text-muted-foreground">
                Use the customer&apos;s registered Egyptian mobile number (010, 011, 012 or 015).
              </p>
            )}
          </div>

          <div className="space-y-2">
            <Label htmlFor="cash-amount">Amount ({currency})</Label>
            <Input
              id="cash-amount"
              inputMode="decimal"
              autoComplete="off"
              placeholder="100.00"
              disabled={mutation.isPending}
              aria-invalid={Boolean(errors.amount)}
              aria-describedby={errors.amount ? 'cash-amount-error' : 'cash-amount-hint'}
              {...register('amount')}
            />
            {errors.amount ? (
              <p id="cash-amount-error" className="text-sm text-destructive">
                {errors.amount.message}
              </p>
            ) : (
              <p id="cash-amount-hint" className="text-xs text-muted-foreground">
                Enter an amount with up to two decimal places. No fee is charged for cash top-ups.
              </p>
            )}
          </div>

          <Button type="submit" className="w-full" loading={mutation.isPending || isSubmitting}>
            {mutation.isPending ? 'Processing top-up…' : 'Top up customer'}
          </Button>
        </form>

        <Alert variant="info">
          <Info />
          <AlertDescription className="text-xs leading-relaxed">
            Retrying the same customer phone and amount reuses the same idempotency key, so it
            cannot debit your wallet twice.
          </AlertDescription>
        </Alert>
      </CardContent>
    </Card>
  );
}

import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { CheckCircle2, CreditCard, Info, XCircle } from 'lucide-react';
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
import { useIdempotencyKey } from '@/hooks/useIdempotencyKey';
import { normalizeApiError } from '@/lib/apiError';
import { formatMoney, normalizeMoneyInput, validateMoneyInput } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { walletService } from '@/services/wallet';
import type { TopUpResponse } from '@/types/api';

const topUpSchema = z.object({
  amount: z.string().superRefine((value, ctx) => {
    const error = validateMoneyInput(value);
    if (error) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, message: error });
    }
  }),
  card_token: z
    .string()
    .trim()
    .min(1, 'Card token is required')
    .max(64, 'Card token must be at most 64 characters'),
});

type TopUpFormValues = z.infer<typeof topUpSchema>;

export function CardTopUpForm({
  currency = 'EGP',
  cardTopUp = walletService.cardTopUp,
}: {
  currency?: string;
  cardTopUp?: typeof walletService.cardTopUp;
}) {
  const queryClient = useQueryClient();
  const queryKeys = useQueryKeys();
  const [lastResult, setLastResult] = useState<TopUpResponse | null>(null);

  const {
    register,
    handleSubmit,
    watch,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<TopUpFormValues>({
    resolver: zodResolver(topUpSchema),
    defaultValues: { amount: '', card_token: '' },
  });

  const amount = watch('amount');
  const cardToken = watch('card_token');
  const signature = `${amount.trim()}|${cardToken.trim()}`;
  const idempotencyKey = useIdempotencyKey(signature);

  const mutation = useMutation({
    mutationFn: (values: TopUpFormValues) =>
      cardTopUp(
        {
          amount: normalizeMoneyInput(values.amount),
          card_token: values.card_token.trim(),
        },
        idempotencyKey,
      ),
    onMutate: () => {
      setLastResult(null);
    },
    onSuccess: (result) => {
      setLastResult(result);
      reset({ amount: '', card_token: '' });
      void queryClient.invalidateQueries({ queryKey: queryKeys.walletRoot });
    },
  });

  const error = mutation.error ? normalizeApiError(mutation.error) : null;
  const declined = error?.status === 402;

  const submit = handleSubmit((values) => {
    if (mutation.isPending) return;
    mutation.mutate(values);
  });

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <span className="flex size-8 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <CreditCard className="size-4" aria-hidden="true" />
          </span>
          <CardTitle>Card top-up</CardTitle>
        </div>
        <CardDescription>Add funds to your PayLink wallet using a card token.</CardDescription>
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
                ? 'Top-up completed'
                : `Top-up ${lastResult.status.toLowerCase()}`}
            </AlertTitle>
            <AlertDescription>
              <p>
                {lastResult.status === 'COMPLETED'
                  ? `${formatMoney(lastResult.amount, currency)} was added to your available balance.`
                  : `Current status: ${lastResult.status.toLowerCase()}. Refresh your wallet before trying again.`}{' '}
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
            {error.isUncertain ? <Info /> : declined ? <XCircle /> : null}
            <AlertTitle>
              {error.isUncertain
                ? 'Top-up result is uncertain'
                : declined
                  ? 'Card declined'
                  : 'Top-up not completed'}
            </AlertTitle>
            <AlertDescription>
              <p>{declined ? error.message || 'The card was declined.' : error.message}</p>
              {declined ? (
                <p className="mt-1 text-xs">
                  No funds were added. Edit the details to try a different card.
                </p>
              ) : null}
              {error.isUncertain ? (
                <p className="mt-1 text-xs">
                  Keep the amount and card token unchanged and submit again: the same idempotency
                  key is reused, so a top-up that was already processed will not be credited twice.
                  You can also refresh the wallet to check your balance first.
                </p>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}

        <form className="space-y-4" onSubmit={submit} noValidate>
          <div className="space-y-2">
            <Label htmlFor="topup-amount">Amount ({currency})</Label>
            <Input
              id="topup-amount"
              inputMode="decimal"
              autoComplete="off"
              placeholder="500.00"
              disabled={mutation.isPending}
              aria-invalid={Boolean(errors.amount)}
              aria-describedby={errors.amount ? 'topup-amount-error' : 'topup-amount-hint'}
              {...register('amount')}
            />
            {errors.amount ? (
              <p id="topup-amount-error" className="text-sm text-destructive">
                {errors.amount.message}
              </p>
            ) : (
              <p id="topup-amount-hint" className="text-xs text-muted-foreground">
                Enter an amount with up to two decimal places.
              </p>
            )}
          </div>

          <div className="space-y-2">
            <Label htmlFor="card-token">Card token</Label>
            <Input
              id="card-token"
              autoComplete="off"
              spellCheck={false}
              placeholder="ok_test_card"
              disabled={mutation.isPending}
              aria-invalid={Boolean(errors.card_token)}
              aria-describedby={errors.card_token ? 'card-token-error' : 'card-token-hint'}
              {...register('card_token')}
            />
            {errors.card_token ? (
              <p id="card-token-error" className="text-sm text-destructive">
                {errors.card_token.message}
              </p>
            ) : (
              <p id="card-token-hint" className="text-xs leading-relaxed text-muted-foreground">
                This backend uses simulated cards: tokens starting with <code>ok</code> succeed and
                tokens starting with <code>declined</code> are declined.
              </p>
            )}
          </div>

          <Button
            type="submit"
            className="w-full"
            loading={mutation.isPending || isSubmitting}
          >
            {mutation.isPending ? 'Processing top-up…' : `Top up ${currency}`}
          </Button>
        </form>

        <Alert variant="info">
          <Info />
          <AlertDescription className="text-xs leading-relaxed">
            The request carries an idempotency key, so retrying the same details will not credit
            your wallet twice.
          </AlertDescription>
        </Alert>
      </CardContent>
    </Card>
  );
}

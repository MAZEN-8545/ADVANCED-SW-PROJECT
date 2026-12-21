import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { CheckCircle2, RotateCcw } from 'lucide-react';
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
import { normalizeApiError } from '@/lib/apiError';
import { useQueryKeys } from '@/lib/portalQuery';
import { formatDateTime } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { paymentsService as defaultPaymentsService } from '@/services/payments';
import type { RefundResponse } from '@/types/api';

type PaymentsApi = typeof defaultPaymentsService;

const refundSchema = z.object({
  reason: z
    .string()
    .trim()
    .min(1, 'Refund reason is required')
    .max(200, 'Refund reason must be at most 200 characters'),
});

type RefundFormValues = z.infer<typeof refundSchema>;

export function RefundRequestPanel({
  reference,
  payments = defaultPaymentsService,
}: {
  reference: string;
  payments?: PaymentsApi;
}) {
  const queryClient = useQueryClient();
  const queryKeys = useQueryKeys();
  const [result, setResult] = useState<RefundResponse | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<RefundFormValues>({
    resolver: zodResolver(refundSchema),
    defaultValues: { reason: '' },
  });

  const mutation = useMutation({
    mutationFn: (values: RefundFormValues) =>
      payments.requestRefund(reference, values.reason.trim()),
    onSuccess: (response) => {
      setResult(response);
      reset();
      void queryClient.invalidateQueries({
        queryKey: queryKeys.paymentEventsRoot(reference),
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.payment(reference),
      });
    },
  });

  const error = mutation.error ? normalizeApiError(mutation.error) : null;

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <span className="flex size-8 items-center justify-center rounded-lg bg-violet-50 text-violet-700">
            <RotateCcw className="size-4" aria-hidden="true" />
          </span>
          <CardTitle>Request a refund</CardTitle>
        </div>
        <CardDescription>
          You can request one full refund for a completed payment. A support review is required
          before any refund is applied.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {result ? (
          <Alert variant="success" className="animate-fade-in">
            <CheckCircle2 />
            <AlertTitle>
              {result.approved_at ? 'Refund approved' : 'Refund request submitted'}
            </AlertTitle>
            <AlertDescription>
              <p>
                Reason: {result.reason}. Requested {formatDateTime(result.requested_at)}.
                {result.approved_at
                  ? ` Approved ${formatDateTime(result.approved_at)}${
                      result.refunded_amount
                        ? ` · Refunded ${formatMoney(result.refunded_amount)}`
                        : ''
                    }.`
                  : ' The request is pending support review; updates will appear in the payment events.'}
              </p>
            </AlertDescription>
          </Alert>
        ) : null}

        {error ? (
          <Alert variant="destructive" className="animate-fade-in">
            <AlertDescription>
              {error.status === 409
                ? `${error.message}. A different refund request already exists for this payment.`
                : error.message}
            </AlertDescription>
          </Alert>
        ) : null}

        <form
          className="space-y-4"
          onSubmit={handleSubmit((values) => {
            if (mutation.isPending) return;
            mutation.mutate(values);
          })}
          noValidate
        >
          <div className="space-y-2">
            <Label htmlFor="refund-reason">Reason for refund</Label>
            <Input
              id="refund-reason"
              placeholder="For example: wrong bill"
              disabled={mutation.isPending}
              aria-invalid={Boolean(errors.reason)}
              aria-describedby={errors.reason ? 'refund-reason-error' : 'refund-reason-hint'}
              {...register('reason')}
            />
            {errors.reason ? (
              <p id="refund-reason-error" className="text-sm text-destructive">
                {errors.reason.message}
              </p>
            ) : (
              <p id="refund-reason-hint" className="text-xs text-muted-foreground">
                Up to 200 characters. Submitting the same reason again is safe.
              </p>
            )}
          </div>
          <Button type="submit" variant="outline" className="w-full" loading={mutation.isPending}>
            Submit refund request
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

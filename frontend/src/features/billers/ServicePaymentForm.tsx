import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { zodResolver } from '@hookform/resolvers/zod';
import { Controller, useForm, type Resolver } from 'react-hook-form';
import {
  AlertTriangle,
  ArrowLeft,
  History,
  Info,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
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
import { formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { paymentsService as defaultPaymentsService } from '@/services/payments';
import { customerPortalPaths, type PortalPaths } from '@/routes/paths';

type PaymentsApi = typeof defaultPaymentsService;
import type { Biller, CatalogService, InquiryResponse, Payment } from '@/types/api';
import { InquirySummary } from '@/features/payments/InquirySummary';
import { PaymentResultCard } from '@/features/payments/PaymentResultCard';
import {
  buildInquiryRequest,
  buildServiceFormSchema,
  defaultPaymentFormValues,
  type PaymentFormValues,
} from './serviceFormSchema';

interface QuotedContext {
  identifierSummary: { label: string; value: string }[];
}

export function ServicePaymentForm({
  biller,
  service,
  onPayAnother,
  payments = defaultPaymentsService,
  portalPaths = customerPortalPaths,
}: {
  biller: Biller;
  service: CatalogService;
  onPayAnother: () => void;
  payments?: PaymentsApi;
  portalPaths?: PortalPaths;
}) {
  const queryClient = useQueryClient();
  const queryKeys = useQueryKeys();
  const [inquiry, setInquiry] = useState<InquiryResponse | null>(null);
  const [quoted, setQuoted] = useState<QuotedContext | null>(null);
  const [payment, setPayment] = useState<Payment | null>(null);
  const [uncertainMessage, setUncertainMessage] = useState<string | null>(null);
  const [quoteStale, setQuoteStale] = useState(false);

  const schema = buildServiceFormSchema(service);
  const {
    control,
    register,
    handleSubmit,
    getValues,
    formState: { errors },
  } = useForm<PaymentFormValues>({
    resolver: zodResolver(schema) as Resolver<PaymentFormValues>,
    defaultValues: defaultPaymentFormValues(service),
  });

  const clearQuoteOnEdit = () => {
    if (inquiry) {
      setInquiry(null);
      setQuoted(null);
      setQuoteStale(false);
      inquiryMutation.reset();
      confirmMutation.reset();
    }
  };

  const inquiryMutation = useMutation({
    mutationFn: (values: PaymentFormValues) =>
      payments.inquire(buildInquiryRequest(service, values)),
    onSuccess: (response, values) => {
      const identifierSummary = service.input_fields
        .map((field) => ({
          label: field.label,
          value: (values.fields[field.name] ?? '').trim(),
        }))
        .filter((item) => item.value.length > 0);
      setQuoted({ identifierSummary });
      setInquiry(response);
      setPayment(null);
      setUncertainMessage(null);
      setQuoteStale(false);
      confirmMutation.reset();
    },
  });

  const confirmKey = useIdempotencyKey(inquiry?.reference ?? 'no-inquiry');
  const confirmMutation = useMutation({
    mutationFn: () => {
      if (!inquiry) throw new Error('An inquiry is required before confirming payment.');
      return payments.confirmPayment(inquiry.reference, confirmKey);
    },
    onSuccess: (result) => {
      setPayment(result);
      setUncertainMessage(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.walletRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.paymentsRoot });
    },
    onError: (error) => {
      const normalized = normalizeApiError(error);
      setQuoteStale(normalized.status === 409);
      if (normalized.isUncertain) {
        setUncertainMessage(normalized.message);
      } else {
        setUncertainMessage(null);
      }
    },
  });

  const onInquirySubmit = (values: PaymentFormValues) => {
    if (inquiryMutation.isPending) return;
    setUncertainMessage(null);
    inquiryMutation.mutate(values);
  };

  const onConfirm = () => {
    if (!inquiry || inquiryMutation.isPending || confirmMutation.isPending) return;
    confirmMutation.mutate();
  };

  const onRetryQuote = () => {
    if (inquiryMutation.isPending) return;
    inquiryMutation.mutate(getValues());
  };

  if (payment) {
    return (
      <PaymentResultCard
        payment={payment}
        billerName={biller.name}
        serviceName={service.name}
        onPayAnother={onPayAnother}
        payments={payments}
        portalPaths={portalPaths}
      />
    );
  }

  if (uncertainMessage && inquiry) {
    return (
      <Card className="mx-auto max-w-2xl border-amber-200">
        <CardHeader>
          <div className="flex items-center gap-2 text-amber-800">
            <span className="flex size-9 items-center justify-center rounded-lg bg-amber-100">
              <ShieldAlert className="size-5" aria-hidden="true" />
            </span>
            <div>
              <CardTitle className="text-amber-950">Payment result uncertain</CardTitle>
              <CardDescription className="text-amber-800">
                {biller.name} · {service.name}
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-5">
          <Alert variant="warning">
            <AlertTriangle />
            <AlertTitle>Do not submit another payment</AlertTitle>
            <AlertDescription>
              <p>
                {uncertainMessage} PayLink may already have received and processed your payment
                request.
              </p>
              <p className="mt-2">
                Check your payment history first. You can also safely re-check this request with the
                same idempotency key; that will return the existing payment instead of creating a
                second one.
              </p>
            </AlertDescription>
          </Alert>

          <div className="rounded-lg bg-muted/60 p-3.5 text-xs text-muted-foreground">
            Inquiry reference: <span className="font-mono text-foreground">{inquiry.reference}</span>
            <br />
            Quoted total: {formatMoney(inquiry.total)} (held funds may remain reserved until the
            final status is known).
          </div>

          <div className="flex flex-col gap-2 sm:flex-row">
            <Button
              type="button"
              className="flex-1"
              onClick={onConfirm}
              loading={confirmMutation.isPending}
            >
              <RefreshCw />
              Check payment status safely
            </Button>
            <Button asChild variant="outline" className="flex-1">
              <Link to={portalPaths.payments}>
                <History />
                View payment history
              </Link>
            </Button>
          </div>
          <p className="text-xs leading-relaxed text-muted-foreground">
            If this request never appears in your history after checking, contact PayLink support
            and quote the inquiry reference above. Do not create a new payment for this bill in the
            meantime.
          </p>
        </CardContent>
      </Card>
    );
  }

  const inquiryError = inquiryMutation.error ? normalizeApiError(inquiryMutation.error) : null;
  const confirmError = confirmMutation.error ? normalizeApiError(confirmMutation.error) : null;
  const busy = inquiryMutation.isPending || confirmMutation.isPending;

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="space-y-1.5">
              <CardTitle>{service.name}</CardTitle>
              <CardDescription>
                {biller.name} · Enter the required details to get the bill amount and fee.
              </CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm">
              <Link to={portalPaths.payBills}>
                <ArrowLeft className="rtl:rotate-180" />
                Back to billers
              </Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {inquiryError ? (
            <Alert variant="destructive" className="mb-5">
              <AlertTriangle />
              <AlertTitle>Inquiry could not be completed</AlertTitle>
              <AlertDescription>
                {inquiryError.message}
                {inquiryError.status === 504
                  ? ' The biller did not respond in time. No payment was created, so you can try again.'
                  : ''}
              </AlertDescription>
            </Alert>
          ) : null}

          <form className="space-y-5" onSubmit={handleSubmit(onInquirySubmit)} noValidate>
            <div className="grid gap-4 sm:grid-cols-2">
              {service.input_fields.map((field) => {
                const fieldError = (
                  errors.fields as
                    | Record<string, { message?: string } | undefined>
                    | undefined
                )?.[field.name];
                const errorId = `field-${field.name}-error`;
                return (
                  <div
                    key={field.name}
                    className={
                      service.input_fields.length === 1 && !service.customer_sets_amount
                        ? 'space-y-2 sm:col-span-2'
                        : 'space-y-2'
                    }
                  >
                    <Label htmlFor={`field-${field.name}`}>
                      {field.label}
                      {!field.is_required ? (
                        <span className="ms-1 font-normal text-muted-foreground">(optional)</span>
                      ) : null}
                    </Label>
                    <Controller
                      control={control}
                      name={`fields.${field.name}`}
                      render={({ field: controllerField }) => (
                        <Input
                          id={`field-${field.name}`}
                          autoComplete="off"
                          disabled={busy}
                          aria-invalid={Boolean(fieldError)}
                          aria-describedby={fieldError ? errorId : undefined}
                          value={controllerField.value ?? ''}
                          onChange={(event) => {
                            controllerField.onChange(event);
                            clearQuoteOnEdit();
                          }}
                          onBlur={controllerField.onBlur}
                          name={controllerField.name}
                          ref={controllerField.ref}
                        />
                      )}
                    />
                    {fieldError?.message ? (
                      <p id={errorId} className="text-sm text-destructive">
                        {fieldError.message}
                      </p>
                    ) : null}
                  </div>
                );
              })}

              {service.customer_sets_amount ? (
                <div className="space-y-2">
                  <Label htmlFor="payment-amount">Amount (EGP)</Label>
                  <Input
                    id="payment-amount"
                    inputMode="decimal"
                    autoComplete="off"
                    placeholder={service.min_amount}
                    disabled={busy}
                    aria-invalid={Boolean(errors.amount)}
                    aria-describedby={errors.amount ? 'payment-amount-error' : 'payment-amount-hint'}
                    {...register('amount', { onChange: clearQuoteOnEdit })}
                  />
                  {errors.amount?.message ? (
                    <p id="payment-amount-error" className="text-sm text-destructive">
                      {errors.amount.message}
                    </p>
                  ) : (
                    <p id="payment-amount-hint" className="text-xs text-muted-foreground">
                      Allowed range: {formatMoney(service.min_amount)} –{' '}
                      {formatMoney(service.max_amount)}.
                    </p>
                  )}
                </div>
              ) : null}
            </div>

            {!service.customer_sets_amount ? (
              <Alert variant="info">
                <Info />
                <AlertDescription className="text-xs leading-relaxed">
                  The bill amount for this service is set by {biller.name}. Submit the inquiry to
                  retrieve the exact bill amount, applicable fee and total payable. You cannot edit
                  the amount yourself.
                </AlertDescription>
              </Alert>
            ) : null}

            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <Button type="submit" loading={inquiryMutation.isPending} disabled={busy}>
                {inquiryMutation.isPending
                  ? 'Fetching inquiry…'
                  : inquiry
                    ? 'Request new inquiry'
                    : 'Get bill inquiry'}
              </Button>
              <p className="text-xs text-muted-foreground">
                No payment is created during inquiry.
              </p>
            </div>
          </form>
        </CardContent>
      </Card>

      {inquiry ? (
        <InquirySummary
          inquiry={inquiry}
          billerName={biller.name}
          serviceName={service.name}
          identifierSummary={quoted?.identifierSummary ?? []}
          errorMessage={confirmError?.message ?? null}
          quoteStale={quoteStale}
          onConfirm={onConfirm}
          isConfirming={confirmMutation.isPending}
          onRefreshQuote={onRetryQuote}
          isRefreshingQuote={inquiryMutation.isPending}
        />
      ) : (
        <Card className="border-dashed xl:sticky xl:top-6 xl:self-start">
          <CardHeader>
            <CardTitle>Your quote will appear here</CardTitle>
            <CardDescription>
              PayLink will ask {biller.name} for the bill amount and calculate the service fee
              before you confirm.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="space-y-4 text-sm">
              <li className="flex gap-3">
                <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-bold text-primary">
                  1
                </span>
                <span>
                  <strong className="block font-semibold">Enter the bill details</strong>
                  <span className="text-muted-foreground">
                    Fields and validation rules come from the active biller catalog.
                  </span>
                </span>
              </li>
              <li className="flex gap-3">
                <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-bold text-primary">
                  2
                </span>
                <span>
                  <strong className="block font-semibold">Review amount, fee and total</strong>
                  <span className="text-muted-foreground">
                    Fees are returned by the backend inquiry; nothing is estimated here.
                  </span>
                </span>
              </li>
              <li className="flex gap-3">
                <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-bold text-primary">
                  3
                </span>
                <span>
                  <strong className="block font-semibold">Confirm securely</strong>
                  <span className="text-muted-foreground">
                    Confirmation uses an idempotency key to prevent accidental duplicate payments.
                  </span>
                </span>
              </li>
            </ol>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

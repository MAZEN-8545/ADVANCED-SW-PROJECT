import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronLeft,
  Clock3,
  History,
  Info,
  RefreshCw,
  RotateCcw,
  XCircle,
} from 'lucide-react';
import { CopyableReference } from '@/components/common/CopyableReference';
import { EmptyState, LoadError } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';
import { EventsTimeline } from '@/features/payments/EventsTimeline';
import { RefundRequestPanel } from '@/features/payments/RefundRequestPanel';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { getPaymentStatusInfo, isTerminalStatus } from '@/features/payments/status';
import { billerNameForCode } from '@/features/billers/catalogMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { catalogService as defaultCatalogService } from '@/services/catalog';
import { paymentsService as defaultPaymentsService } from '@/services/payments';
import { customerPortalPaths, type PortalPaths } from '@/routes/paths';
import type { PaymentStatus } from '@/types/api';

type CatalogApi = typeof defaultCatalogService;
type PaymentsApi = typeof defaultPaymentsService;

export function PaymentDetailsPage({
  payments = defaultPaymentsService,
  catalog = defaultCatalogService,
  portalPaths = customerPortalPaths,
}: {
  payments?: PaymentsApi;
  catalog?: CatalogApi;
  portalPaths?: PortalPaths;
} = {}) {
  useDocumentTitle('Payment details');
  const queryKeys = useQueryKeys();
  const { reference = '' } = useParams<{ reference: string }>();

  const paymentQuery = useQuery({
    queryKey: queryKeys.payment(reference),
    queryFn: () => payments.getPayment(reference),
    enabled: Boolean(reference),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && !isTerminalStatus(data.status) ? 15_000 : false;
    },
  });

  const eventsQuery = useQuery({
    queryKey: queryKeys.paymentEvents(reference, 100, 0),
    queryFn: () => payments.getPaymentEvents(reference, 100, 0),
    enabled: Boolean(reference),
    refetchInterval: paymentQuery.data && !isTerminalStatus(paymentQuery.data.status) ? 15_000 : false,
  });

  const billersQuery = useQuery({
    queryKey: queryKeys.billers,
    queryFn: catalog.getBillers,
  });

  const payment = paymentQuery.data;

  const refresh = () => {
    void paymentQuery.refetch();
    void eventsQuery.refetch();
  };

  if (!reference) {
    return (
      <EmptyState
        title="Payment reference is missing"
        description="Open a payment from your payment history."
        action={
          <Button asChild>
            <Link to={portalPaths.payments}>Go to payment history</Link>
          </Button>
        }
      />
    );
  }

  if (paymentQuery.isPending) {
    return (
      <div className="space-y-6">
        <PageHeader title="Payment details" />
        <Card>
          <CardContent className="space-y-4 p-6">
            <Skeleton className="h-8 w-48" />
            <Skeleton className="h-5 w-full max-w-md" />
            <Skeleton className="h-24 w-full" />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="space-y-4 p-6">
            <Skeleton className="h-5 w-32" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </CardContent>
        </Card>
      </div>
    );
  }

  if (paymentQuery.isError) {
    const error = normalizeApiError(paymentQuery.error);
    if (error.status === 404 || error.status === 422) {
      return (
        <div className="space-y-6">
          <PageHeader title="Payment details" />
          <EmptyState
            icon={History}
            title="Payment not found"
            description="This payment reference does not exist on your account, or the reference is invalid."
            action={
              <Button asChild>
                <Link to={portalPaths.payments}>Back to payment history</Link>
              </Button>
            }
          />
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <PageHeader title="Payment details" />
        <LoadError
          title="Could not load payment details"
          message={error.message}
          onRetry={() => void paymentQuery.refetch()}
        />
      </div>
    );
  }

  if (!payment) return null;

  const info = getPaymentStatusInfo(payment.status);
  const billerName = billerNameForCode(payment.biller_code, billersQuery.data);
  const eventsError = eventsQuery.isError ? normalizeApiError(eventsQuery.error) : null;
  const statusTone: PaymentStatus = payment.status;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Payment details"
        description="Receipt, status information and the full event timeline for this payment."
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link to={portalPaths.payments}>
                <ArrowLeft className="rtl:rotate-180" />
                Payment history
              </Link>
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={refresh}
              disabled={paymentQuery.isFetching || eventsQuery.isFetching}
            >
              <RefreshCw
                className={
                  paymentQuery.isFetching || eventsQuery.isFetching ? 'animate-spin' : undefined
                }
              />
              Refresh
            </Button>
          </>
        }
      />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)]">
        <div className="space-y-6">
          <Card className="overflow-hidden">
            <div
              className={
                payment.status === 'Completed'
                  ? 'border-b border-emerald-100 bg-emerald-50/70 px-6 py-5'
                  : payment.status === 'Refunded'
                    ? 'border-b border-violet-100 bg-violet-50/70 px-6 py-5'
                    : payment.status === 'Failed' || payment.status === 'Rejected'
                      ? 'border-b border-rose-100 bg-rose-50/70 px-6 py-5'
                      : 'border-b border-amber-100 bg-amber-50/70 px-6 py-5'
              }
            >
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-1.5">
                  <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Payment total
                  </p>
                  <p className="text-3xl font-bold tracking-tight tabular-nums">
                    {formatMoney(payment.total)}
                  </p>
                  <p className="text-sm text-muted-foreground">{info.description}</p>
                </div>
                <StatusBadge status={statusTone} className="text-sm" />
              </div>
            </div>

            <CardContent className="space-y-6 p-6">
              {payment.status === 'Completed' ? (
                <Alert variant="success">
                  <CheckCircle2 />
                  <AlertTitle>Payment completed</AlertTitle>
                  <AlertDescription>
                    The biller confirmed this payment. The total was captured from your wallet.
                  </AlertDescription>
                </Alert>
              ) : null}

              {payment.status === 'Unknown' ? (
                <Alert variant="warning">
                  <AlertTriangle />
                  <AlertTitle>Status is uncertain — do not pay again</AlertTitle>
                  <AlertDescription>
                    The biller has not returned a definitive result. Funds remain held while PayLink
                    retries automatically. This page refreshes periodically; you can also refresh
                    manually. Do not submit another payment for this bill.
                  </AlertDescription>
                </Alert>
              ) : null}

              {payment.status === 'Refunded' ? (
                <Alert variant="info">
                  <RotateCcw />
                  <AlertTitle>Payment refunded</AlertTitle>
                  <AlertDescription>
                    The payment failed and the full held total was returned to your wallet.
                    {payment.reason ? ` Reason: ${payment.reason}.` : ''}
                    {payment.biller_reference
                      ? ` Biller reference: ${payment.biller_reference}.`
                      : ''}
                  </AlertDescription>
                </Alert>
              ) : null}

              {payment.status === 'Failed' || payment.status === 'Rejected' ? (
                <Alert variant="destructive">
                  <XCircle />
                  <AlertTitle>
                    {payment.status === 'Rejected' ? 'Payment rejected' : 'Payment failed'}
                  </AlertTitle>
                  <AlertDescription>
                    {payment.reason ? `Reason: ${payment.reason}.` : info.description}
                  </AlertDescription>
                </Alert>
              ) : null}

              {!info.terminal && payment.status !== 'Unknown' ? (
                <Alert variant="info">
                  <Clock3 />
                  <AlertTitle>Payment is still processing</AlertTitle>
                  <AlertDescription>
                    This page refreshes automatically until the payment reaches a final status.
                  </AlertDescription>
                </Alert>
              ) : null}

              <dl className="grid gap-x-6 gap-y-4 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    Payment reference
                  </dt>
                  <dd className="mt-1">
                    <CopyableReference value={payment.reference} />
                  </dd>
                </div>
                <div>
                  <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    Biller
                  </dt>
                  <dd className="mt-1 font-medium">
                    {billerName}
                    <span className="ms-2 text-xs font-normal text-muted-foreground">
                      {payment.biller_code}
                    </span>
                  </dd>
                </div>
                <div>
                  <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    Created
                  </dt>
                  <dd className="mt-1">{formatDateTime(payment.created_at)}</dd>
                </div>
                <div>
                  <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    Last updated
                  </dt>
                  <dd className="mt-1">{formatDateTime(payment.updated_at)}</dd>
                </div>
                <div>
                  <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    Biller reference
                  </dt>
                  <dd className="mt-1 break-all font-mono text-xs">
                    {payment.biller_reference ?? 'Not provided'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    Inquiry reference
                  </dt>
                  <dd className="mt-1 break-all font-mono text-xs">{payment.inquiry_reference}</dd>
                </div>
                {payment.next_query_at ? (
                  <div>
                    <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                      Next automatic status check
                    </dt>
                    <dd className="mt-1">{formatDateTime(payment.next_query_at)}</dd>
                  </div>
                ) : null}
              </dl>

              <Separator />

              <dl className="space-y-2.5 text-sm">
                <div className="flex items-center justify-between gap-4">
                  <dt className="text-muted-foreground">Bill amount</dt>
                  <dd className="font-medium tabular-nums">{formatMoney(payment.amount)}</dd>
                </div>
                <div className="flex items-center justify-between gap-4">
                  <dt className="text-muted-foreground">Service fee</dt>
                  <dd className="font-medium tabular-nums">{formatMoney(payment.fee)}</dd>
                </div>
                <Separator />
                <div className="flex items-center justify-between gap-4 text-base">
                  <dt className="font-semibold">Total amount</dt>
                  <dd className="font-bold tabular-nums">{formatMoney(payment.total)}</dd>
                </div>
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Payment events</CardTitle>
              <CardDescription>
                Status transitions, biller interactions and refund events in occurrence order.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {eventsQuery.isPending ? (
                <div className="space-y-4">
                  {Array.from({ length: 3 }).map((_, index) => (
                    <div key={index} className="flex gap-4">
                      <Skeleton className="size-8 rounded-full" />
                      <Skeleton className="h-20 flex-1" />
                    </div>
                  ))}
                </div>
              ) : eventsError ? (
                <LoadError
                  title="Could not load payment events"
                  message={eventsError.message}
                  onRetry={() => void eventsQuery.refetch()}
                />
              ) : (
                <EventsTimeline events={eventsQuery.data ?? []} />
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-5">
          <Card>
            <CardHeader>
              <CardTitle>Need to do something else?</CardTitle>
              <CardDescription>Payment reference and next steps.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <Button asChild className="w-full">
                <Link to={portalPaths.payBills}>Pay another bill</Link>
              </Button>
              <Button asChild variant="outline" className="w-full">
                <Link to={portalPaths.wallet}>Open wallet</Link>
              </Button>
              <Button asChild variant="ghost" className="w-full">
                <Link to={portalPaths.payments}>
                  <ChevronLeft className="rtl:rotate-180" />
                  All payments
                </Link>
              </Button>
            </CardContent>
          </Card>

          {payment.status === 'Completed' ? (
            <RefundRequestPanel reference={payment.reference} payments={payments} />
          ) : null}

          {payment.status !== 'Completed' ? (
            <Alert variant="info">
              <Info />
              <AlertDescription className="text-xs leading-relaxed">
                Refund requests are available for completed payments only. Failed and refunded
                payments show their failure reason in the summary and event timeline above.
              </AlertDescription>
            </Alert>
          ) : null}

          <p className="text-xs text-muted-foreground">
            Share reference{' '}
            <Link
              to={portalPaths.paymentDetails(payment.reference)}
              className="font-mono text-foreground underline-offset-4 hover:underline"
            >
              {payment.reference}
            </Link>{' '}
            when contacting support about this payment.
          </p>
        </div>
      </div>
    </div>
  );
}

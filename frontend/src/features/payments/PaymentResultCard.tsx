import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock3,
  Info,
  RefreshCw,
  RotateCcw,
  XCircle,
} from 'lucide-react';
import { CopyableReference } from '@/components/common/CopyableReference';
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
import { formatDateTime } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { paymentsService as defaultPaymentsService } from '@/services/payments';
import type { Payment } from '@/types/api';
import { customerPortalPaths, type PortalPaths } from '@/routes/paths';
import { getPaymentStatusInfo, isTerminalStatus } from './status';
import { StatusBadge, StatusIcon } from './StatusBadge';

type PaymentsApi = typeof defaultPaymentsService;

export function PaymentResultCard({
  payment: initialPayment,
  billerName,
  serviceName,
  onPayAnother,
  payments = defaultPaymentsService,
  portalPaths = customerPortalPaths,
}: {
  payment: Payment;
  billerName: string;
  serviceName?: string;
  onPayAnother: () => void;
  payments?: PaymentsApi;
  portalPaths?: PortalPaths;
}) {
  const queryKeys = useQueryKeys();
  const detailQuery = useQuery({
    queryKey: queryKeys.payment(initialPayment.reference),
    queryFn: () => payments.getPayment(initialPayment.reference),
    initialData: initialPayment,
    refetchInterval: (query) => {
      const current = query.state.data ?? initialPayment;
      return isTerminalStatus(current.status) ? false : 10_000;
    },
  });

  const payment = detailQuery.data ?? initialPayment;
  const info = getPaymentStatusInfo(payment.status);
  const isPending = !info.terminal;
  const currency = 'EGP';

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
      <Card className="overflow-hidden">
        <div
          className={
            payment.status === 'Completed'
              ? 'border-b border-emerald-100 bg-emerald-50/70 px-6 py-5'
              : payment.status === 'Unknown' ||
                  payment.status === 'Initiated' ||
                  payment.status === 'FundsHeld' ||
                  payment.status === 'SentToBiller'
                ? 'border-b border-amber-100 bg-amber-50/70 px-6 py-5'
                : payment.status === 'Refunded'
                  ? 'border-b border-violet-100 bg-violet-50/70 px-6 py-5'
                  : 'border-b border-rose-100 bg-rose-50/70 px-6 py-5'
          }
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className="flex size-10 items-center justify-center rounded-full bg-card shadow-sm ring-1 ring-border">
                <StatusIcon status={payment.status} className="size-5" />
              </span>
              <div>
                <p className="text-sm font-semibold text-foreground">
                  {payment.status === 'Completed'
                    ? 'Payment completed'
                    : payment.status === 'Unknown'
                      ? 'Payment result pending'
                      : payment.status === 'Refunded'
                        ? 'Payment refunded'
                        : payment.status === 'Rejected'
                          ? 'Payment rejected'
                          : payment.status === 'Failed'
                            ? 'Payment failed'
                            : 'Payment in progress'}
                </p>
                <p className="text-xs text-muted-foreground">{info.description}</p>
              </div>
            </div>
            <StatusBadge status={payment.status} />
          </div>
        </div>

        <CardContent className="space-y-5 p-6">
          {payment.status === 'Completed' ? (
            <Alert variant="success">
              <CheckCircle2 />
              <AlertTitle>Payment confirmed by the biller</AlertTitle>
              <AlertDescription>
                Your wallet was charged the total shown below. Keep the payment reference for your
                records.
              </AlertDescription>
            </Alert>
          ) : null}

          {payment.status === 'Unknown' ? (
            <Alert variant="warning">
              <AlertTriangle />
              <AlertTitle>Do not submit this payment again</AlertTitle>
              <AlertDescription>
                The biller did not return a definitive result. The total remains held in your wallet
                while PayLink retries automatically. Check the status here or in payment history.
              </AlertDescription>
            </Alert>
          ) : null}

          {payment.status === 'Refunded' ? (
            <Alert variant="info">
              <RotateCcw />
              <AlertTitle>Held amount returned</AlertTitle>
              <AlertDescription>
                The payment did not complete. The full held amount, including any fee, was
                released back to your available balance.
                {payment.reason ? ` Biller reason: ${payment.reason}.` : ''}
              </AlertDescription>
            </Alert>
          ) : null}

          {payment.status === 'Rejected' || payment.status === 'Failed' ? (
            <Alert variant="destructive">
              <XCircle />
              <AlertTitle>
                {payment.status === 'Rejected' ? 'Payment rejected before capture' : 'Payment failed'}
              </AlertTitle>
              <AlertDescription>
                {payment.reason ? `Reason: ${payment.reason}.` : info.description}
              </AlertDescription>
            </Alert>
          ) : null}

          {isPending && payment.status !== 'Unknown' ? (
            <Alert variant="info">
              <Clock3 />
              <AlertTitle>Payment is still being processed</AlertTitle>
              <AlertDescription>
                Funds are reserved while the biller processes the payment. Refresh the status or
                check payment history shortly.
              </AlertDescription>
            </Alert>
          ) : null}

          <dl className="grid gap-4 sm:grid-cols-2">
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
                Status
              </dt>
              <dd className="mt-1 text-sm font-semibold">{info.label}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Biller
              </dt>
              <dd className="mt-1 text-sm font-medium">{billerName}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Service
              </dt>
              <dd className="mt-1 text-sm font-medium">{serviceName ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Created
              </dt>
              <dd className="mt-1 text-sm">{formatDateTime(payment.created_at)}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Biller reference
              </dt>
              <dd className="mt-1 break-all font-mono text-xs">
                {payment.biller_reference ?? 'Not provided'}
              </dd>
            </div>
          </dl>

          <Separator />

          <dl className="space-y-2.5 text-sm">
            <div className="flex items-center justify-between gap-4">
              <dt className="text-muted-foreground">Bill amount</dt>
              <dd className="font-medium tabular-nums">{formatMoney(payment.amount, currency)}</dd>
            </div>
            <div className="flex items-center justify-between gap-4">
              <dt className="text-muted-foreground">Service fee</dt>
              <dd className="font-medium tabular-nums">{formatMoney(payment.fee, currency)}</dd>
            </div>
            <Separator />
            <div className="flex items-center justify-between gap-4 text-base">
              <dt className="font-semibold">Total</dt>
              <dd className="font-bold tabular-nums">{formatMoney(payment.total, currency)}</dd>
            </div>
          </dl>
        </CardContent>
      </Card>

      <div className="space-y-4">
        <Card>
          <CardHeader>
            <CardTitle>What happens next?</CardTitle>
            <CardDescription>
              Follow this payment or start another bill payment.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {isPending ? (
              <Button
                type="button"
                variant="outline"
                className="w-full"
                onClick={() => void detailQuery.refetch()}
                loading={detailQuery.isFetching}
              >
                <RefreshCw />
                Refresh payment status
              </Button>
            ) : null}
            <Button asChild className="w-full">
              <Link to={portalPaths.paymentDetails(payment.reference)}>
                View payment details
                <ArrowRight className="rtl:rotate-180" />
              </Link>
            </Button>
            <Button type="button" variant="outline" className="w-full" onClick={onPayAnother}>
              Pay another bill
            </Button>
            <Button asChild variant="ghost" className="w-full">
              <Link to={portalPaths.payments}>Go to payment history</Link>
            </Button>
          </CardContent>
        </Card>

        <Alert variant="info">
          <Info />
          <AlertDescription className="text-xs leading-relaxed">
            This receipt reflects the payment snapshot returned by PayLink. If the status is still
            pending, use <strong>Refresh payment status</strong> or the payment details page instead
            of submitting a new payment.
          </AlertDescription>
        </Alert>
      </div>
    </div>
  );
}

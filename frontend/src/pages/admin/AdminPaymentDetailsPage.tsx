import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bell,
  History,
  Info,
  ReceiptText,
  RefreshCw,
  RotateCcw,
  ScrollText,
  Wallet,
} from 'lucide-react';
import { EmptyState, LoadError } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { RefundStateBadge } from '@/components/admin/AdminBadges';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { EventsTimeline } from '@/features/payments/EventsTimeline';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, humanizeToken, shortenReference } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { adminService } from '@/services/admin';
import { adminPaths } from '@/routes/paths';

function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre className="max-h-72 overflow-auto rounded-lg border border-border/70 bg-muted/30 p-3 font-mono text-[11px] leading-relaxed text-foreground">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function AdminPaymentDetailsPage() {
  useDocumentTitle('Payment detail · Admin');
  const { reference = '' } = useParams<{ reference: string }>();

  const query = useQuery({
    queryKey: ['admin', 'payment', reference],
    queryFn: () => adminService.getPaymentDetails(reference),
    enabled: Boolean(reference),
  });

  if (!reference) {
    return (
      <EmptyState
        title="Payment reference is missing"
        description="Open a payment from the admin payments table."
        action={
          <Button asChild>
            <Link to={adminPaths.payments}>Back to payments</Link>
          </Button>
        }
      />
    );
  }

  if (query.isPending) {
    return (
      <div className="space-y-6">
        <PageHeader title="Payment detail" />
        <Card>
          <CardContent className="space-y-4 p-6">
            <Skeleton className="h-8 w-56" />
            <Skeleton className="h-5 w-full max-w-lg" />
            <Skeleton className="h-28 w-full" />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="space-y-4 p-6">
            <Skeleton className="h-5 w-32" />
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-20 w-full" />
          </CardContent>
        </Card>
      </div>
    );
  }

  if (query.isError) {
    const error = normalizeApiError(query.error);
    if (error.status === 404 || error.status === 422) {
      return (
        <div className="space-y-6">
          <PageHeader title="Payment detail" />
          <EmptyState
            icon={History}
            title="Payment not found"
            description="This payment reference does not exist or is not valid."
            action={
              <Button asChild>
                <Link to={adminPaths.payments}>Back to payments</Link>
              </Button>
            }
          />
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <PageHeader title="Payment detail" />
        <LoadError
          title="Could not load payment detail"
          message={error.message}
          onRetry={() => void query.refetch()}
        />
      </div>
    );
  }

  const detail = query.data;
  if (!detail) return null;
  const { payment, refund } = detail;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Payment detail"
        description="Full payment record, event timeline, wallet ledger, notifications, refund state and audit trail."
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link to={adminPaths.payments}>
                <ArrowLeft className="rtl:rotate-180" />
                Payments
              </Link>
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
            >
              <RefreshCw className={query.isFetching ? 'animate-spin' : undefined} />
              Refresh
            </Button>
          </>
        }
      />

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5">
              <CardTitle className="flex items-center gap-2">
                <ReceiptText className="size-4 text-primary" aria-hidden="true" />
                {payment.biller_code.toUpperCase()} payment
              </CardTitle>
              <CardDescription className="break-all font-mono text-xs">
                {payment.reference}
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={payment.status} />
              <RefundStateBadge
                requested={Boolean(refund)}
                approved={Boolean(refund?.approved_at)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-5">
          <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-border/70 p-3.5">
              <dt className="text-xs text-muted-foreground">Bill amount</dt>
              <dd className="mt-1 text-lg font-bold tabular-nums">{formatMoney(payment.amount)}</dd>
            </div>
            <div className="rounded-lg border border-border/70 p-3.5">
              <dt className="text-xs text-muted-foreground">Fee</dt>
              <dd className="mt-1 text-lg font-bold tabular-nums">{formatMoney(payment.fee)}</dd>
            </div>
            <div className="rounded-lg border border-border/70 p-3.5">
              <dt className="text-xs text-muted-foreground">Total charged</dt>
              <dd className="mt-1 text-lg font-bold tabular-nums">{formatMoney(payment.total)}</dd>
            </div>
            <div className="rounded-lg border border-border/70 p-3.5">
              <dt className="text-xs text-muted-foreground">Query attempts</dt>
              <dd className="mt-1 text-lg font-bold tabular-nums">{payment.query_attempts}</dd>
            </div>
          </dl>

          <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-xs text-muted-foreground">Biller reference</dt>
              <dd className="mt-0.5 break-all font-mono text-xs">{payment.biller_reference ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Inquiry reference</dt>
              <dd className="mt-0.5 break-all font-mono text-xs">{payment.inquiry_reference}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Payer</dt>
              <dd className="mt-0.5">
                <span className="font-medium">{detail.payer_name ?? '—'}</span>{' '}
                <span className="font-mono text-xs text-muted-foreground">
                  {detail.payer_phone ?? ''}
                </span>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Payer account ID</dt>
              <dd className="mt-0.5 break-all font-mono text-xs">{detail.payer_id}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Created</dt>
              <dd className="mt-0.5">{formatDateTime(payment.created_at)}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Last updated</dt>
              <dd className="mt-0.5">{formatDateTime(payment.updated_at)}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Next query at</dt>
              <dd className="mt-0.5">{formatDateTime(payment.next_query_at)}</dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="text-xs text-muted-foreground">Reason / failure detail</dt>
              <dd className="mt-0.5 break-words">{payment.reason ?? '—'}</dd>
            </div>
          </dl>
        </CardContent>
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <RotateCcw className="size-4 text-primary" aria-hidden="true" />
              Refund state
            </CardTitle>
            <CardDescription>
              Refunds are reviewed and approved by Support staff. Admin Portal access is read-only.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {!refund ? (
              <p className="rounded-lg border border-dashed border-border bg-muted/30 px-4 py-6 text-center text-sm text-muted-foreground">
                No refund has been requested for this payment.
              </p>
            ) : (
              <div className="space-y-4">
                <Alert variant={refund.approved_at ? 'success' : 'warning'}>
                  <AlertDescription>
                    {refund.approved_at
                      ? 'This refund has been approved and processed.'
                      : 'This refund request is awaiting support review.'}
                  </AlertDescription>
                </Alert>
                <dl className="grid gap-4 sm:grid-cols-2 text-sm">
                  <div>
                    <dt className="text-xs text-muted-foreground">Reason</dt>
                    <dd className="mt-0.5">{refund.reason}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-muted-foreground">Requested at</dt>
                    <dd className="mt-0.5">{formatDateTime(refund.requested_at)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-muted-foreground">Approved at</dt>
                    <dd className="mt-0.5">{formatDateTime(refund.approved_at)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-muted-foreground">Approved by</dt>
                    <dd className="mt-0.5 break-all font-mono text-xs">
                      {refund.approved_by ?? '—'}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-muted-foreground">Refunded amount</dt>
                    <dd className="mt-0.5 font-semibold tabular-nums">
                      {formatMoney(refund.refunded_amount)}
                    </dd>
                  </div>
                </dl>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <History className="size-4 text-primary" aria-hidden="true" />
              Event timeline
            </CardTitle>
            <CardDescription>State transitions and biller interactions in order.</CardDescription>
          </CardHeader>
          <CardContent>
            <EventsTimeline events={detail.events} />
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Wallet className="size-4 text-primary" aria-hidden="true" />
              Wallet ledger entries
            </CardTitle>
            <CardDescription>Ledger movements linked to this payment reference.</CardDescription>
          </CardHeader>
          <CardContent>
            {detail.ledger_entries.length === 0 ? (
              <p className="text-sm text-muted-foreground">No ledger entries recorded.</p>
            ) : (
              <JsonBlock value={detail.ledger_entries} />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Bell className="size-4 text-primary" aria-hidden="true" />
              Notifications
            </CardTitle>
            <CardDescription>Notification delivery history for this payment.</CardDescription>
          </CardHeader>
          <CardContent>
            {detail.notifications.length === 0 ? (
              <p className="text-sm text-muted-foreground">No notifications recorded.</p>
            ) : (
              <JsonBlock value={detail.notifications} />
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ScrollText className="size-4 text-primary" aria-hidden="true" />
            Payment audit trail
          </CardTitle>
          <CardDescription>Audit entries where this payment is the object.</CardDescription>
        </CardHeader>
        <CardContent>
          {detail.audit.length === 0 ? (
            <p className="text-sm text-muted-foreground">No audit entries recorded.</p>
          ) : (
            <ul className="space-y-3">
              {detail.audit.map((entry, index) => (
                <li
                  key={`${entry.action}-${entry.occurred_at}-${index}`}
                  className="rounded-lg border border-border/70 p-3.5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold">{humanizeToken(entry.action)}</p>
                      <p className="mt-0.5 text-xs text-muted-foreground">
                        {formatDateTime(entry.occurred_at)} · {entry.actor_role}
                        {entry.actor_id ? ` · ${shortenReference(entry.actor_id, 6)}` : ''}
                      </p>
                    </div>
                    <Badge variant="neutral">{entry.action}</Badge>
                  </div>
                  {entry.reason ? (
                    <p className="mt-2 text-sm text-muted-foreground">
                      <span className="font-medium text-foreground">Reason:</span> {entry.reason}
                    </p>
                  ) : null}
                  {Object.keys(entry.details ?? {}).length > 0 ? (
                    <div className="mt-2.5">
                      <JsonBlock value={entry.details} />
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <p className="mt-4 flex items-start gap-2 text-xs text-muted-foreground">
            <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            Admin tokens cannot call support-only refund approval endpoints.
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

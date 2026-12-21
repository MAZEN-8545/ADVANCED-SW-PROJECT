import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  CreditCard,
  ReceiptText,
  RefreshCw,
} from 'lucide-react';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { billerNameForCode } from '@/features/billers/catalogMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, shortenReference } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { catalogService as defaultCatalogService } from '@/services/catalog';
import { paymentsService as defaultPaymentsService } from '@/services/payments';
import { customerPortalPaths, type PortalPaths } from '@/routes/paths';

const PAGE_SIZE = 10;

type CatalogApi = typeof defaultCatalogService;
type PaymentsApi = typeof defaultPaymentsService;

export function PaymentHistoryPage({
  payments: paymentsApi = defaultPaymentsService,
  catalog = defaultCatalogService,
  portalPaths = customerPortalPaths,
}: {
  payments?: PaymentsApi;
  catalog?: CatalogApi;
  portalPaths?: PortalPaths;
} = {}) {
  useDocumentTitle('Payment history');
  const queryKeys = useQueryKeys();
  const [searchParams, setSearchParams] = useSearchParams();
  const parsedPage = Number(searchParams.get('page'));
  const page = Number.isFinite(parsedPage) && parsedPage >= 1 ? Math.floor(parsedPage) : 1;
  const offset = (page - 1) * PAGE_SIZE;

  const paymentsQuery = useQuery({
    queryKey: queryKeys.payments(PAGE_SIZE, offset),
    queryFn: () => paymentsApi.getPayments(PAGE_SIZE, offset),
  });
  const billersQuery = useQuery({
    queryKey: queryKeys.billers,
    queryFn: catalog.getBillers,
  });

  const setPage = (nextPage: number) => {
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      if (nextPage <= 1) {
        next.delete('page');
      } else {
        next.set('page', String(nextPage));
      }
      return next;
    });
  };

  const payments = paymentsQuery.data ?? [];
  const hasPrevious = page > 1;
  const hasNext = payments.length === PAGE_SIZE;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Payment history"
        description="Every bill payment on your account, newest first. Open a payment to see its receipt and event timeline."
        actions={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void paymentsQuery.refetch()}
              disabled={paymentsQuery.isFetching}
            >
              <RefreshCw className={paymentsQuery.isFetching ? 'animate-spin' : undefined} />
              Refresh
            </Button>
            <Button asChild size="sm">
              <Link to={portalPaths.payBills}>
                <CreditCard />
                Pay a bill
              </Link>
            </Button>
          </>
        }
      />

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5">
              <CardTitle>Payments</CardTitle>
              <CardDescription>
                Page {page}
                {payments.length > 0
                  ? ` · Showing ${offset + 1}–${offset + payments.length}`
                  : ''}
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {paymentsQuery.isPending ? (
            <TableSkeleton rows={6} columns={5} />
          ) : paymentsQuery.isError ? (
            <LoadError
              title="Could not load payment history"
              message={normalizeApiError(paymentsQuery.error).message}
              onRetry={() => void paymentsQuery.refetch()}
            />
          ) : payments.length === 0 && page === 1 ? (
            <EmptyState
              icon={ReceiptText}
              title="No payments yet"
              description="Once you pay a bill, the payment and its status will appear here."
              action={
                <Button asChild size="sm">
                  <Link to={portalPaths.payBills}>Pay your first bill</Link>
                </Button>
              }
            />
          ) : payments.length === 0 ? (
            <EmptyState
              icon={ReceiptText}
              title="No payments on this page"
              description="You have reached the end of your payment history."
              action={
                <Button type="button" variant="outline" size="sm" onClick={() => setPage(Math.max(1, page - 1))}>
                  <ChevronLeft className="rtl:rotate-180" />
                  Previous page
                </Button>
              }
            />
          ) : (
            <>
              <div className="hidden overflow-x-auto lg:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                      <th className="pb-3 pe-4 text-start font-semibold">Reference</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Biller</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Amount</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Fee</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Date</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Status</th>
                      <th className="pb-3 text-end font-semibold">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {payments.map((payment) => (
                      <tr key={payment.reference}>
                        <td className="py-3.5 pe-4">
                          <Link
                            to={portalPaths.paymentDetails(payment.reference)}
                            className="font-mono text-xs font-medium text-primary underline-offset-4 hover:underline"
                            title={payment.reference}
                          >
                            {shortenReference(payment.reference, 7)}
                          </Link>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">
                            {billerNameForCode(payment.biller_code, billersQuery.data)}
                          </p>
                          <p className="text-xs text-muted-foreground">{payment.biller_code}</p>
                        </td>
                        <td className="py-3.5 pe-4 text-end font-medium tabular-nums">
                          {formatMoney(payment.amount)}
                        </td>
                        <td className="py-3.5 pe-4 text-end text-muted-foreground tabular-nums">
                          {formatMoney(payment.fee)}
                        </td>
                        <td className="py-3.5 pe-4 text-xs text-muted-foreground">
                          {formatDateTime(payment.created_at)}
                        </td>
                        <td className="py-3.5 pe-4">
                          <StatusBadge status={payment.status} showIcon={false} />
                        </td>
                        <td className="py-3.5 text-end">
                          <Button asChild variant="ghost" size="sm">
                            <Link to={portalPaths.paymentDetails(payment.reference)}>
                              Details
                              <ArrowRight className="rtl:rotate-180" />
                            </Link>
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <ul className="divide-y divide-border/70 lg:hidden">
                {payments.map((payment) => (
                  <li key={payment.reference} className="space-y-3 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold">
                          {billerNameForCode(payment.biller_code, billersQuery.data)}
                        </p>
                        <p className="text-xs text-muted-foreground">{payment.biller_code}</p>
                      </div>
                      <StatusBadge status={payment.status} showIcon={false} />
                    </div>
                    <div className="grid grid-cols-2 gap-3 text-sm">
                      <div>
                        <p className="text-xs text-muted-foreground">Amount</p>
                        <p className="font-medium tabular-nums">{formatMoney(payment.amount)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-muted-foreground">Fee</p>
                        <p className="text-muted-foreground tabular-nums">{formatMoney(payment.fee)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-muted-foreground">Date</p>
                        <p className="text-xs">{formatDateTime(payment.created_at)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-muted-foreground">Reference</p>
                        <p className="font-mono text-xs">{shortenReference(payment.reference, 6)}</p>
                      </div>
                    </div>
                    <Button asChild variant="outline" size="sm" className="w-full">
                      <Link to={portalPaths.paymentDetails(payment.reference)}>
                        View details
                        <ArrowRight className="rtl:rotate-180" />
                      </Link>
                    </Button>
                  </li>
                ))}
              </ul>

              {hasPrevious || hasNext ? (
                <div className="mt-5 flex items-center justify-between gap-3 border-t border-border/70 pt-4">
                  <p className="text-xs text-muted-foreground">Page {page}</p>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!hasPrevious}
                      onClick={() => setPage(Math.max(1, page - 1))}
                    >
                      <ChevronLeft className="rtl:rotate-180" />
                      Previous
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!hasNext}
                      onClick={() => setPage(page + 1)}
                    >
                      Next
                      <ChevronRight className="rtl:rotate-180" />
                    </Button>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </CardContent>
      </Card>

    </div>
  );
}

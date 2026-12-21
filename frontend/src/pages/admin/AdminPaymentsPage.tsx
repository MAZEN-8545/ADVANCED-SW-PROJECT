import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, FilterX, ReceiptText, RefreshCw } from 'lucide-react';
import { AdminPagination } from '@/components/admin/AdminPagination';
import { RefundStateBadge } from '@/components/admin/AdminBadges';
import { AdminFilterBar, AdminSearchField } from '@/components/admin/AdminToolbar';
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
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, shortenReference } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { adminService } from '@/services/admin';
import { adminPaymentDetailsPath } from '@/routes/paths';
import type { PaymentStatus } from '@/types/api';

const PAGE_SIZE = 20;
const STATUS_OPTIONS: PaymentStatus[] = [
  'Initiated',
  'FundsHeld',
  'SentToBiller',
  'Completed',
  'Failed',
  'Unknown',
  'Rejected',
  'Refunded',
];

export function AdminPaymentsPage() {
  useDocumentTitle('Payments · Admin');
  const [searchInput, setSearchInput] = useState('');
  const search = useDebouncedValue(searchInput.trim(), 250);
  const [status, setStatus] = useState<'ALL' | PaymentStatus>('ALL');
  const [billerInput, setBillerInput] = useState('');
  const billerCode = useDebouncedValue(billerInput.trim(), 250);
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    setOffset(0);
  }, [search, status, billerCode, dateFrom, dateTo]);

  const query = useQuery({
    queryKey: ['admin', 'payments', { search, status, billerCode, dateFrom, dateTo, offset }],
    queryFn: () =>
      adminService.getPayments({
        search: search || undefined,
        status: status === 'ALL' ? undefined : status,
        biller_code: billerCode || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;
  const hasFilters =
    Boolean(searchInput) || status !== 'ALL' || Boolean(billerInput) || Boolean(dateFrom) || Boolean(dateTo);

  const clearFilters = () => {
    setSearchInput('');
    setStatus('ALL');
    setBillerInput('');
    setDateFrom('');
    setDateTo('');
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Payments"
        description="Search and filter every customer payment, then open a payment for support-level detail."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            <RefreshCw className={query.isFetching ? 'animate-spin' : undefined} />
            Refresh
          </Button>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Payment records</CardTitle>
          <CardDescription>
            {data ? `${data.total} payment${data.total === 1 ? '' : 's'} match` : 'Loading payments…'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AdminFilterBar>
            <AdminSearchField
              id="payment-search"
              label="Search payments"
              value={searchInput}
              onChange={setSearchInput}
              placeholder="Reference, payer name or phone"
            />
            <div className="w-full sm:w-44">
              <label htmlFor="payment-status" className="sr-only">
                Payment status
              </label>
              <Select value={status} onValueChange={(value) => setStatus(value as typeof status)}>
                <SelectTrigger id="payment-status" aria-label="Payment status">
                  <SelectValue placeholder="All statuses" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All statuses</SelectItem>
                  {STATUS_OPTIONS.map((option) => (
                    <SelectItem key={option} value={option}>
                      {option}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="w-full sm:w-40">
              <label htmlFor="payment-biller" className="sr-only">
                Biller code
              </label>
              <Input
                id="payment-biller"
                value={billerInput}
                onChange={(event) => setBillerInput(event.target.value)}
                placeholder="Biller code"
              />
            </div>
            <div className="w-full sm:w-40">
              <label htmlFor="payment-date-from" className="sr-only">
                From date
              </label>
              <Input
                id="payment-date-from"
                type="date"
                aria-label="From date"
                value={dateFrom}
                onChange={(event) => setDateFrom(event.target.value)}
              />
            </div>
            <div className="w-full sm:w-40">
              <label htmlFor="payment-date-to" className="sr-only">
                To date
              </label>
              <Input
                id="payment-date-to"
                type="date"
                aria-label="To date"
                value={dateTo}
                onChange={(event) => setDateTo(event.target.value)}
              />
            </div>
            {hasFilters ? (
              <Button variant="ghost" size="sm" onClick={clearFilters}>
                <FilterX />
                Clear filters
              </Button>
            ) : null}
          </AdminFilterBar>

          {query.isPending ? (
            <TableSkeleton rows={6} columns={6} />
          ) : error ? (
            <LoadError
              title="Could not load payments"
              message={error.message}
              onRetry={() => void query.refetch()}
            />
          ) : !data || data.items.length === 0 ? (
            <EmptyState
              icon={ReceiptText}
              title="No payments found"
              description="No payment matches the current search and filters."
              action={
                hasFilters ? (
                  <Button variant="outline" size="sm" onClick={clearFilters}>
                    Clear filters
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <>
              <div className="hidden overflow-x-auto lg:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                      <th className="pb-3 pe-4 text-start font-semibold">Reference</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Payer</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Biller</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Total</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Status</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Refund</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Created</th>
                      <th className="pb-3 text-end font-semibold">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.items.map((payment) => (
                      <tr key={payment.reference}>
                        <td className="py-3.5 pe-4">
                          <Link
                            to={adminPaymentDetailsPath(payment.reference)}
                            className="font-mono text-xs font-medium text-primary underline-offset-4 hover:underline"
                            title={payment.reference}
                          >
                            {shortenReference(payment.reference, 7)}
                          </Link>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">{payment.payer_name ?? 'Unknown payer'}</p>
                          <p className="font-mono text-xs text-muted-foreground">
                            {payment.payer_phone ?? shortenReference(payment.payer_id, 6)}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium uppercase">{payment.biller_code}</p>
                          <p className="font-mono text-xs text-muted-foreground">
                            {payment.biller_reference ?? '—'}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4 text-end font-medium tabular-nums">
                          {formatMoney(payment.total)}
                          <p className="text-xs font-normal text-muted-foreground">
                            Fee {formatMoney(payment.fee)}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <StatusBadge status={payment.status} showIcon={false} />
                        </td>
                        <td className="py-3.5 pe-4">
                          <RefundStateBadge
                            requested={payment.refund_requested}
                            approved={payment.refund_approved}
                          />
                        </td>
                        <td className="py-3.5 pe-4 text-xs text-muted-foreground">
                          {formatDateTime(payment.created_at)}
                        </td>
                        <td className="py-3.5 text-end">
                          <Button asChild variant="ghost" size="sm">
                            <Link to={adminPaymentDetailsPath(payment.reference)}>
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
                {data.items.map((payment) => (
                  <li key={payment.reference} className="space-y-3 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold uppercase">{payment.biller_code}</p>
                        <p className="font-mono text-xs text-muted-foreground">
                          {shortenReference(payment.reference, 7)}
                        </p>
                      </div>
                      <StatusBadge status={payment.status} showIcon={false} />
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <p className="text-muted-foreground">Payer</p>
                        <p className="font-medium">{payment.payer_name ?? 'Unknown payer'}</p>
                      </div>
                      <div>
                        <p className="text-muted-foreground">Total</p>
                        <p className="font-medium tabular-nums">{formatMoney(payment.total)}</p>
                      </div>
                      <div>
                        <p className="text-muted-foreground">Created</p>
                        <p>{formatDateTime(payment.created_at)}</p>
                      </div>
                      <div>
                        <p className="text-muted-foreground">Refund</p>
                        <RefundStateBadge
                          requested={payment.refund_requested}
                          approved={payment.refund_approved}
                        />
                      </div>
                    </div>
                    <Button asChild variant="outline" size="sm" className="w-full">
                      <Link to={adminPaymentDetailsPath(payment.reference)}>
                        View details
                        <ArrowRight className="rtl:rotate-180" />
                      </Link>
                    </Button>
                  </li>
                ))}
              </ul>

              <AdminPagination
                total={data.total}
                limit={data.limit}
                offset={data.offset}
                onChange={setOffset}
              />
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

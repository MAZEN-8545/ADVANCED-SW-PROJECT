import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, Info, RefreshCw, RotateCcw } from 'lucide-react';
import { AdminPagination } from '@/components/admin/AdminPagination';
import { AdminFilterBar, AdminSearchField } from '@/components/admin/AdminToolbar';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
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
import type { AdminRefundItem } from '@/types/api';

const PAGE_SIZE = 20;

function RefundStatusBadge({ refund }: { refund: AdminRefundItem }) {
  return refund.approved_at ? (
    <Badge variant="success">Approved</Badge>
  ) : (
    <Badge variant="warning">Pending review</Badge>
  );
}

export function AdminRefundsPage() {
  useDocumentTitle('Refunds · Admin');
  const [searchInput, setSearchInput] = useState('');
  const search = useDebouncedValue(searchInput.trim(), 250);
  const [status, setStatus] = useState<'all' | 'pending' | 'approved'>('all');
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    setOffset(0);
  }, [search, status]);

  const query = useQuery({
    queryKey: ['admin', 'refunds', { search, status, offset }],
    queryFn: () =>
      adminService.getRefunds({
        search: search || undefined,
        status,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Refunds"
        description="Read-only view of customer refund requests and their approval state."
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

      <Alert variant="info">
        <Info />
        <AlertDescription>
          Refund approvals remain support-only. Admins can inspect refund state here and open
          the linked payment for full detail, but cannot approve refunds from this portal.
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Refund requests</CardTitle>
          <CardDescription>
            {data ? `${data.total} refund request${data.total === 1 ? '' : 's'} found` : 'Loading refunds…'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AdminFilterBar>
            <AdminSearchField
              id="refund-search"
              label="Search refunds"
              value={searchInput}
              onChange={setSearchInput}
              placeholder="Reference, payer, biller or reason"
            />
            <div className="w-full sm:w-48">
              <label htmlFor="refund-status" className="sr-only">
                Refund status
              </label>
              <Select value={status} onValueChange={(value) => setStatus(value as typeof status)}>
                <SelectTrigger id="refund-status" aria-label="Refund status">
                  <SelectValue placeholder="All refunds" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All refunds</SelectItem>
                  <SelectItem value="pending">Pending review</SelectItem>
                  <SelectItem value="approved">Approved</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </AdminFilterBar>

          {query.isPending ? (
            <TableSkeleton rows={5} columns={5} />
          ) : error ? (
            <LoadError
              title="Could not load refunds"
              message={error.message}
              onRetry={() => void query.refetch()}
            />
          ) : !data || data.items.length === 0 ? (
            <EmptyState
              icon={RotateCcw}
              title="No refunds found"
              description="No refund request matches the current filters."
            />
          ) : (
            <>
              <div className="hidden overflow-x-auto lg:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                      <th className="pb-3 pe-4 text-start font-semibold">Payment</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Payer</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Reason</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Payment total</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Refund status</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Requested</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Approved</th>
                      <th className="pb-3 text-end font-semibold">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.items.map((refund) => (
                      <tr key={refund.reference}>
                        <td className="py-3.5 pe-4">
                          <Link
                            to={adminPaymentDetailsPath(refund.reference)}
                            className="font-mono text-xs font-medium text-primary underline-offset-4 hover:underline"
                            title={refund.reference}
                          >
                            {shortenReference(refund.reference, 7)}
                          </Link>
                          <p className="mt-1">
                            <StatusBadge status={refund.payment_status} showIcon={false} />
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">{refund.payer_name ?? 'Unknown payer'}</p>
                          <p className="font-mono text-xs text-muted-foreground">
                            {refund.payer_phone ?? shortenReference(refund.payer_id, 6)}
                          </p>
                          <p className="text-xs uppercase text-muted-foreground">
                            {refund.biller_code}
                          </p>
                        </td>
                        <td className="max-w-64 py-3.5 pe-4">
                          <p className="line-clamp-3 text-xs leading-relaxed">{refund.reason}</p>
                        </td>
                        <td className="py-3.5 pe-4 text-end font-medium tabular-nums">
                          {formatMoney(refund.payment_total)}
                          {refund.refunded_amount ? (
                            <p className="text-xs font-normal text-muted-foreground">
                              Refunded {formatMoney(refund.refunded_amount)}
                            </p>
                          ) : null}
                        </td>
                        <td className="py-3.5 pe-4">
                          <RefundStatusBadge refund={refund} />
                        </td>
                        <td className="py-3.5 pe-4 text-xs text-muted-foreground">
                          {formatDateTime(refund.requested_at)}
                        </td>
                        <td className="py-3.5 pe-4 text-xs text-muted-foreground">
                          {formatDateTime(refund.approved_at)}
                          {refund.approved_by ? (
                            <p className="font-mono">{shortenReference(refund.approved_by, 6)}</p>
                          ) : null}
                        </td>
                        <td className="py-3.5 text-end">
                          <Button asChild variant="ghost" size="sm">
                            <Link to={adminPaymentDetailsPath(refund.reference)}>
                              Payment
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
                {data.items.map((refund) => (
                  <li key={refund.reference} className="space-y-3 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold uppercase">{refund.biller_code}</p>
                        <p className="font-mono text-xs text-muted-foreground">
                          {shortenReference(refund.reference, 7)}
                        </p>
                      </div>
                      <RefundStatusBadge refund={refund} />
                    </div>
                    <p className="text-xs leading-relaxed text-muted-foreground">{refund.reason}</p>
                    <dl className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <dt className="text-muted-foreground">Payer</dt>
                        <dd>{refund.payer_name ?? 'Unknown payer'}</dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Payment total</dt>
                        <dd className="font-medium tabular-nums">
                          {formatMoney(refund.payment_total)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Requested</dt>
                        <dd>{formatDateTime(refund.requested_at)}</dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Approved</dt>
                        <dd>{formatDateTime(refund.approved_at)}</dd>
                      </div>
                    </dl>
                    <Button asChild variant="outline" size="sm" className="w-full">
                      <Link to={adminPaymentDetailsPath(refund.reference)}>
                        Open payment detail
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

import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, CheckCircle2, RefreshCw, RotateCcw } from 'lucide-react';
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
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { useAdminToast } from '@/features/admin/AdminToastProvider';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, shortenReference } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { adminService } from '@/services/admin';
import { adminPaymentDetailsPath } from '@/routes/paths';
import type { AdminRefundItem } from '@/types/api';

const PAGE_SIZE = 20;

export function AdminSupportRefundsPage() {
  useDocumentTitle('Support refund queue · Admin');
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState('');
  const search = useDebouncedValue(searchInput.trim(), 250);
  const [status, setStatus] = useState<'pending' | 'approved' | 'all'>('pending');
  const [offset, setOffset] = useState(0);
  const [approving, setApproving] = useState<AdminRefundItem | null>(null);

  useEffect(() => {
    setOffset(0);
  }, [search, status]);

  const query = useQuery({
    queryKey: ['admin', 'support-refunds', { search, status, offset }],
    queryFn: () =>
      adminService.getSupportRefunds({
        search: search || undefined,
        status,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const approveMutation = useMutation({
    mutationFn: (reference: string) => adminService.approveRefund(reference),
    onSuccess: () => {
      notify('Refund approved and customer wallet credited.');
      setApproving(null);
      void queryClient.invalidateQueries({ queryKey: ['admin', 'support-refunds'] });
      void queryClient.invalidateQueries({ queryKey: ['admin', 'refunds'] });
      void queryClient.invalidateQueries({ queryKey: ['admin', 'overview'] });
    },
    onError: (error) => {
      notify(normalizeApiError(error).message, 'error');
    },
  });

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Support refund queue"
        description="Review pending customer refund requests and approve eligible refunds. Every approval is audited."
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
        <CheckCircle2 />
        <AlertDescription>
          You are signed in with a Support staff account. Refund approvals call the
          support-only approval endpoint and are unavailable to Administrator tokens.
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Refund requests</CardTitle>
          <CardDescription>
            {data ? `${data.total} refund request${data.total === 1 ? '' : 's'} found` : 'Loading queue…'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AdminFilterBar>
            <AdminSearchField
              id="support-refund-search"
              label="Search refund queue"
              value={searchInput}
              onChange={setSearchInput}
              placeholder="Reference, payer, biller or reason"
            />
            <div className="w-full sm:w-48">
              <label htmlFor="support-refund-status" className="sr-only">
                Refund status
              </label>
              <Select value={status} onValueChange={(value) => setStatus(value as typeof status)}>
                <SelectTrigger id="support-refund-status" aria-label="Refund status">
                  <SelectValue placeholder="Pending review" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="pending">Pending review</SelectItem>
                  <SelectItem value="approved">Approved</SelectItem>
                  <SelectItem value="all">All refunds</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </AdminFilterBar>

          {query.isPending ? (
            <TableSkeleton rows={5} columns={5} />
          ) : error ? (
            <LoadError
              title="Could not load refund queue"
              message={error.message}
              onRetry={() => void query.refetch()}
            />
          ) : !data || data.items.length === 0 ? (
            <EmptyState
              icon={RotateCcw}
              title="No refund requests"
              description="There are no refund requests matching the current filters."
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
                      <th className="pb-3 pe-4 text-end font-semibold">Amount</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Requested</th>
                      <th className="pb-3 pe-4 text-start font-semibold">State</th>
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
                        </td>
                        <td className="max-w-64 py-3.5 pe-4 text-xs leading-relaxed">
                          {refund.reason}
                        </td>
                        <td className="py-3.5 pe-4 text-end font-medium tabular-nums">
                          {formatMoney(refund.refunded_amount ?? refund.payment_total)}
                        </td>
                        <td className="py-3.5 pe-4 text-xs text-muted-foreground">
                          {formatDateTime(refund.requested_at)}
                        </td>
                        <td className="py-3.5 pe-4">
                          {refund.approved_at ? (
                            <Badge variant="success">Approved</Badge>
                          ) : (
                            <Badge variant="warning">Pending review</Badge>
                          )}
                        </td>
                        <td className="py-3.5 text-end">
                          {refund.approved_at ? (
                            <Button asChild variant="ghost" size="sm">
                              <Link to={adminPaymentDetailsPath(refund.reference)}>
                                Payment
                                <ArrowRight className="rtl:rotate-180" />
                              </Link>
                            </Button>
                          ) : (
                            <Button size="sm" onClick={() => setApproving(refund)}>
                              Approve refund
                            </Button>
                          )}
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
                      {refund.approved_at ? (
                        <Badge variant="success">Approved</Badge>
                      ) : (
                        <Badge variant="warning">Pending review</Badge>
                      )}
                    </div>
                    <p className="text-xs leading-relaxed text-muted-foreground">{refund.reason}</p>
                    <dl className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <dt className="text-muted-foreground">Payer</dt>
                        <dd>{refund.payer_name ?? 'Unknown payer'}</dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Amount</dt>
                        <dd className="font-medium tabular-nums">
                          {formatMoney(refund.refunded_amount ?? refund.payment_total)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Requested</dt>
                        <dd>{formatDateTime(refund.requested_at)}</dd>
                      </div>
                    </dl>
                    {refund.approved_at ? (
                      <Button asChild variant="outline" size="sm" className="w-full">
                        <Link to={adminPaymentDetailsPath(refund.reference)}>
                          Open payment detail
                        </Link>
                      </Button>
                    ) : (
                      <Button size="sm" className="w-full" onClick={() => setApproving(refund)}>
                        Approve refund
                      </Button>
                    )}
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

      <ConfirmDialog
        open={Boolean(approving)}
        onOpenChange={(open) => {
          if (!open && !approveMutation.isPending) setApproving(null);
        }}
        title="Approve this refund?"
        description={
          approving
            ? `This credits ${formatMoney(approving.payment_total)} back to ${approving.payer_name ?? 'the customer'} and reverses the fee and commission. This action cannot be undone.`
            : undefined
        }
        confirmLabel="Approve refund"
        loading={approveMutation.isPending}
        onConfirm={() => {
          if (approving) approveMutation.mutate(approving.reference);
        }}
      />
    </div>
  );
}

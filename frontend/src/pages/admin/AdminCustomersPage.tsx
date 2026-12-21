import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, Unlock, UserX, Users } from 'lucide-react';
import { AdminPagination } from '@/components/admin/AdminPagination';
import { AccountStatusBadge } from '@/components/admin/AdminBadges';
import { AdminFilterBar, AdminSearchField } from '@/components/admin/AdminToolbar';
import { BlockAccountDialog } from '@/components/admin/BlockAccountDialog';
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
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { useAdminToast } from '@/features/admin/AdminToastProvider';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, shortenReference } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { adminService } from '@/services/admin';
import type { AccountBlockPayload, AdminCustomer } from '@/types/api';

const PAGE_SIZE = 20;

export function AdminCustomersPage() {
  useDocumentTitle('Customers · Admin');
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState('');
  const search = useDebouncedValue(searchInput.trim(), 250);
  const [status, setStatus] = useState<'ALL' | 'ACTIVE' | 'BLOCKED'>('ALL');
  const [offset, setOffset] = useState(0);
  const [blocking, setBlocking] = useState<AdminCustomer | null>(null);
  const [unblocking, setUnblocking] = useState<AdminCustomer | null>(null);

  useEffect(() => {
    setOffset(0);
  }, [search, status]);

  const query = useQuery({
    queryKey: ['admin', 'customers', { search, status, offset }],
    queryFn: () =>
      adminService.getCustomers({
        search: search || undefined,
        status: status === 'ALL' ? undefined : status,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['admin', 'customers'] });

  const blockMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: AccountBlockPayload }) =>
      adminService.blockAccount(id, payload),
    onSuccess: () => {
      notify('Customer account blocked.');
      setBlocking(null);
      void invalidate();
    },
    onError: (error) => notify(normalizeApiError(error).message, 'error'),
  });

  const unblockMutation = useMutation({
    mutationFn: (id: string) => adminService.unblockAccount(id),
    onSuccess: () => {
      notify('Customer account unblocked.');
      setUnblocking(null);
      void invalidate();
    },
    onError: (error) => notify(normalizeApiError(error).message, 'error'),
  });

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Customers"
        description="Search, review and block or unblock customer accounts."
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
          <CardTitle>Customer accounts</CardTitle>
          <CardDescription>
            {data ? `${data.total} customer${data.total === 1 ? '' : 's'} found` : 'Loading accounts…'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AdminFilterBar>
            <AdminSearchField
              id="customer-search"
              label="Search customers"
              value={searchInput}
              onChange={setSearchInput}
              placeholder="Name, phone, email or account ID"
            />
            <div className="w-full sm:w-44">
              <label htmlFor="customer-status" className="sr-only">
                Filter by status
              </label>
              <Select value={status} onValueChange={(value) => setStatus(value as typeof status)}>
                <SelectTrigger id="customer-status" aria-label="Filter by status">
                  <SelectValue placeholder="All statuses" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">All statuses</SelectItem>
                  <SelectItem value="ACTIVE">Active</SelectItem>
                  <SelectItem value="BLOCKED">Blocked</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </AdminFilterBar>

          {query.isPending ? (
            <TableSkeleton rows={6} columns={5} />
          ) : error ? (
            <LoadError
              title="Could not load customers"
              message={error.message}
              onRetry={() => void query.refetch()}
            />
          ) : !data || data.items.length === 0 ? (
            <EmptyState
              icon={Users}
              title="No customers found"
              description="Try changing the search term or status filter."
            />
          ) : (
            <>
              <div className="hidden overflow-x-auto lg:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                      <th className="pb-3 pe-4 text-start font-semibold">Customer</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Phone</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Status</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Wallet available</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Held</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Blocked until</th>
                      <th className="pb-3 text-end font-semibold">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.items.map((customer) => (
                      <tr key={customer.id}>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">{customer.display_name}</p>
                          <p className="font-mono text-xs text-muted-foreground">
                            {shortenReference(customer.id, 8)}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-mono text-xs">{customer.phone_number ?? '—'}</p>
                          <p className="text-xs text-muted-foreground">{customer.email ?? '—'}</p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <AccountStatusBadge status={customer.status} />
                        </td>
                        <td className="py-3.5 pe-4 text-end tabular-nums">
                          {formatMoney(customer.wallet_available)}
                        </td>
                        <td className="py-3.5 pe-4 text-end text-muted-foreground tabular-nums">
                          {formatMoney(customer.wallet_held)}
                        </td>
                        <td className="py-3.5 pe-4 text-xs text-muted-foreground">
                          {customer.blocked_until ? formatDateTime(customer.blocked_until) : '—'}
                        </td>
                        <td className="py-3.5 text-end">
                          {customer.status === 'BLOCKED' ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => setUnblocking(customer)}
                            >
                              <Unlock />
                              Unblock
                            </Button>
                          ) : (
                            <Button
                              variant="outline"
                              size="sm"
                              className="text-destructive hover:text-destructive"
                              onClick={() => setBlocking(customer)}
                            >
                              <UserX />
                              Block
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <ul className="divide-y divide-border/70 lg:hidden">
                {data.items.map((customer) => (
                  <li key={customer.id} className="space-y-3 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold">{customer.display_name}</p>
                        <p className="font-mono text-xs text-muted-foreground">
                          {customer.phone_number ?? '—'}
                        </p>
                      </div>
                      <AccountStatusBadge status={customer.status} />
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <p className="text-muted-foreground">Available</p>
                        <p className="font-medium tabular-nums">
                          {formatMoney(customer.wallet_available)}
                        </p>
                      </div>
                      <div>
                        <p className="text-muted-foreground">Held</p>
                        <p className="tabular-nums">{formatMoney(customer.wallet_held)}</p>
                      </div>
                      {customer.blocked_until ? (
                        <div className="col-span-2">
                          <p className="text-muted-foreground">Blocked until</p>
                          <p>{formatDateTime(customer.blocked_until)}</p>
                        </div>
                      ) : null}
                    </div>
                    {customer.status === 'BLOCKED' ? (
                      <Button
                        variant="outline"
                        size="sm"
                        className="w-full"
                        onClick={() => setUnblocking(customer)}
                      >
                        <Unlock />
                        Unblock
                      </Button>
                    ) : (
                      <Button
                        variant="outline"
                        size="sm"
                        className="w-full text-destructive hover:text-destructive"
                        onClick={() => setBlocking(customer)}
                      >
                        <UserX />
                        Block account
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

      <BlockAccountDialog
        open={Boolean(blocking)}
        onOpenChange={(open) => {
          if (!open && !blockMutation.isPending) setBlocking(null);
        }}
        accountName={blocking?.display_name ?? ''}
        loading={blockMutation.isPending}
        onConfirm={(payload) => {
          if (blocking) blockMutation.mutate({ id: blocking.id, payload });
        }}
      />

      <ConfirmDialog
        open={Boolean(unblocking)}
        onOpenChange={(open) => {
          if (!open && !unblockMutation.isPending) setUnblocking(null);
        }}
        title={`Unblock ${unblocking?.display_name ?? 'account'}?`}
        description="The customer will be able to perform money movements again."
        confirmLabel="Unblock account"
        loading={unblockMutation.isPending}
        onConfirm={() => {
          if (unblocking) unblockMutation.mutate(unblocking.id);
        }}
      />
    </div>
  );
}

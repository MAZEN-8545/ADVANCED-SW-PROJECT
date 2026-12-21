import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BadgeCheck, Plus, RefreshCw, Unlock, UserX } from 'lucide-react';
import { AdminPagination } from '@/components/admin/AdminPagination';
import { AccountStatusBadge } from '@/components/admin/AdminBadges';
import { AdminFilterBar, AdminSearchField } from '@/components/admin/AdminToolbar';
import { BlockAccountDialog } from '@/components/admin/BlockAccountDialog';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { useAdminToast } from '@/features/admin/AdminToastProvider';
import { EGYPTIAN_MOBILE_MESSAGE, EGYPTIAN_MOBILE_REGEX } from '@/features/auth/schemas';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, shortenReference } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { adminService } from '@/services/admin';
import type {
  AccountBlockPayload,
  AdminAgent,
  AdminAgentCreateRequest,
} from '@/types/api';

const PAGE_SIZE = 20;

interface AgentForm {
  phone_number: string;
  password: string;
  display_name: string;
  email: string;
  terminal_code: string;
  shop_name: string;
  shop_address: string;
}

const EMPTY_FORM: AgentForm = {
  phone_number: '',
  password: '',
  display_name: '',
  email: '',
  terminal_code: '',
  shop_name: '',
  shop_address: '',
};

function validateAgentForm(form: AgentForm): { payload?: AdminAgentCreateRequest; error?: string } {
  if (!form.display_name.trim()) return { error: 'Full name is required.' };
  if (!EGYPTIAN_MOBILE_REGEX.test(form.phone_number)) {
    return { error: EGYPTIAN_MOBILE_MESSAGE };
  }
  if (form.password.length < 8 || form.password.length > 128) {
    return { error: 'Password must be 8–128 characters.' };
  }
  const email = form.email.trim();
  if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return { error: 'Enter a valid email address or leave it empty.' };
  }
  if (!form.terminal_code.trim()) return { error: 'Terminal code is required.' };
  if (!form.shop_name.trim()) return { error: 'Shop name is required.' };
  if (!form.shop_address.trim()) return { error: 'Shop address is required.' };
  return {
    payload: {
      phone_number: form.phone_number,
      password: form.password,
      display_name: form.display_name.trim(),
      email: email || null,
      terminal_code: form.terminal_code.trim(),
      shop_name: form.shop_name.trim(),
      shop_address: form.shop_address.trim(),
    },
  };
}

function CreateAgentDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<AgentForm>(EMPTY_FORM);
  const [validationError, setValidationError] = useState<string | null>(null);

  const createMutation = useMutation({
    mutationFn: (payload: AdminAgentCreateRequest) => adminService.createAgent(payload),
    onSuccess: () => {
      notify('Agent account created.');
      onOpenChange(false);
      void queryClient.invalidateQueries({ queryKey: ['admin', 'agents'] });
    },
    onError: (error) => notify(normalizeApiError(error).message, 'error'),
  });

  useEffect(() => {
    if (open) {
      setForm(EMPTY_FORM);
      setValidationError(null);
      createMutation.reset();
    }
    // Reset only when the dialog opens; mutation state is intentionally not a dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const update = (field: keyof AgentForm, value: string) => {
    setForm((current) => ({ ...current, [field]: value }));
  };

  const submit = () => {
    const result = validateAgentForm(form);
    if (!result.payload) {
      setValidationError(result.error ?? 'Please review the form.');
      return;
    }
    setValidationError(null);
    createMutation.mutate(result.payload);
  };

  const apiError = createMutation.isError ? normalizeApiError(createMutation.error) : null;

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(next) => {
        if (!next && createMutation.isPending) return;
        onOpenChange(next);
      }}
      title="Create agent account"
      description="Provision a shop agent with a phone number and password they can use to sign in."
      confirmLabel="Create agent"
      onConfirm={submit}
      loading={createMutation.isPending}
    >
      {validationError || apiError ? (
        <Alert variant="destructive">
          <AlertDescription>{validationError ?? apiError?.message}</AlertDescription>
        </Alert>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="agent-display-name">Full name</Label>
          <Input
            id="agent-display-name"
            value={form.display_name}
            onChange={(event) => update('display_name', event.target.value)}
            maxLength={100}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="agent-phone">Phone number</Label>
          <Input
            id="agent-phone"
            inputMode="numeric"
            value={form.phone_number}
            onChange={(event) => update('phone_number', event.target.value)}
            placeholder="01xxxxxxxxx"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="agent-email">Email (optional)</Label>
          <Input
            id="agent-email"
            type="email"
            value={form.email}
            onChange={(event) => update('email', event.target.value)}
          />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="agent-password">Password</Label>
          <Input
            id="agent-password"
            type="password"
            autoComplete="new-password"
            value={form.password}
            onChange={(event) => update('password', event.target.value)}
          />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="agent-terminal">Terminal code</Label>
          <Input
            id="agent-terminal"
            value={form.terminal_code}
            onChange={(event) => update('terminal_code', event.target.value)}
            maxLength={30}
          />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="agent-shop-name">Shop name</Label>
          <Input
            id="agent-shop-name"
            value={form.shop_name}
            onChange={(event) => update('shop_name', event.target.value)}
            maxLength={100}
          />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="agent-shop-address">Shop address</Label>
          <Input
            id="agent-shop-address"
            value={form.shop_address}
            onChange={(event) => update('shop_address', event.target.value)}
            maxLength={200}
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

export function AdminAgentsPage() {
  useDocumentTitle('Agents · Admin');
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState('');
  const search = useDebouncedValue(searchInput.trim(), 250);
  const [status, setStatus] = useState<'ALL' | 'ACTIVE' | 'BLOCKED'>('ALL');
  const [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false);
  const [blocking, setBlocking] = useState<AdminAgent | null>(null);
  const [unblocking, setUnblocking] = useState<AdminAgent | null>(null);

  useEffect(() => {
    setOffset(0);
  }, [search, status]);

  const query = useQuery({
    queryKey: ['admin', 'agents', { search, status, offset }],
    queryFn: () =>
      adminService.getAgents({
        search: search || undefined,
        status: status === 'ALL' ? undefined : status,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['admin', 'agents'] });

  const blockMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: AccountBlockPayload }) =>
      adminService.blockAccount(id, payload),
    onSuccess: () => {
      notify('Agent account blocked.');
      setBlocking(null);
      void invalidate();
    },
    onError: (error) => notify(normalizeApiError(error).message, 'error'),
  });

  const unblockMutation = useMutation({
    mutationFn: (id: string) => adminService.unblockAccount(id),
    onSuccess: () => {
      notify('Agent account unblocked.');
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
        title="Agents"
        description="Provision shop agents and manage their account access."
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
            >
              <RefreshCw className={query.isFetching ? 'animate-spin' : undefined} />
              Refresh
            </Button>
            <Button size="sm" onClick={() => setCreating(true)}>
              <Plus />
              Create agent
            </Button>
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Agent accounts</CardTitle>
          <CardDescription>
            {data ? `${data.total} agent${data.total === 1 ? '' : 's'} found` : 'Loading agents…'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AdminFilterBar>
            <AdminSearchField
              id="agent-search"
              label="Search agents"
              value={searchInput}
              onChange={setSearchInput}
              placeholder="Name, phone, terminal code or shop"
            />
            <div className="w-full sm:w-44">
              <label htmlFor="agent-status" className="sr-only">
                Filter by status
              </label>
              <Select value={status} onValueChange={(value) => setStatus(value as typeof status)}>
                <SelectTrigger id="agent-status" aria-label="Filter by status">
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
              title="Could not load agents"
              message={error.message}
              onRetry={() => void query.refetch()}
            />
          ) : !data || data.items.length === 0 ? (
            <EmptyState
              icon={BadgeCheck}
              title="No agents found"
              description="Create an agent or adjust the current filters."
            />
          ) : (
            <>
              <div className="hidden overflow-x-auto lg:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                      <th className="pb-3 pe-4 text-start font-semibold">Agent</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Terminal</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Shop</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Phone</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Status</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Wallet available</th>
                      <th className="pb-3 text-end font-semibold">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.items.map((agent) => (
                      <tr key={agent.id}>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">{agent.display_name}</p>
                          <p className="font-mono text-xs text-muted-foreground">
                            {shortenReference(agent.id, 8)}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4 font-mono text-xs">
                          {agent.terminal_code ?? '—'}
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">{agent.shop_name ?? '—'}</p>
                          <p className="text-xs text-muted-foreground">
                            {agent.shop_address ?? '—'}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="font-mono text-xs">{agent.phone_number ?? '—'}</p>
                          <p className="text-xs text-muted-foreground">{agent.email ?? '—'}</p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <AccountStatusBadge status={agent.status} />
                          {agent.blocked_until ? (
                            <p className="mt-1 text-[11px] text-muted-foreground">
                              Until {formatDateTime(agent.blocked_until)}
                            </p>
                          ) : null}
                        </td>
                        <td className="py-3.5 pe-4 text-end tabular-nums">
                          <p>{formatMoney(agent.wallet_available)}</p>
                          <p className="text-xs text-muted-foreground">
                            Held {formatMoney(agent.wallet_held)}
                          </p>
                        </td>
                        <td className="py-3.5 text-end">
                          {agent.status === 'BLOCKED' ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => setUnblocking(agent)}
                            >
                              <Unlock />
                              Unblock
                            </Button>
                          ) : (
                            <Button
                              variant="outline"
                              size="sm"
                              className="text-destructive hover:text-destructive"
                              onClick={() => setBlocking(agent)}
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
                {data.items.map((agent) => (
                  <li key={agent.id} className="space-y-3 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold">{agent.display_name}</p>
                        <p className="font-mono text-xs text-muted-foreground">
                          {agent.phone_number ?? '—'}
                        </p>
                      </div>
                      <AccountStatusBadge status={agent.status} />
                    </div>
                    <dl className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <dt className="text-muted-foreground">Terminal</dt>
                        <dd className="font-mono">{agent.terminal_code ?? '—'}</dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Shop</dt>
                        <dd>{agent.shop_name ?? '—'}</dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Available</dt>
                        <dd className="font-medium tabular-nums">
                          {formatMoney(agent.wallet_available)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Held</dt>
                        <dd className="tabular-nums">{formatMoney(agent.wallet_held)}</dd>
                      </div>
                    </dl>
                    {agent.status === 'BLOCKED' ? (
                      <Button
                        variant="outline"
                        size="sm"
                        className="w-full"
                        onClick={() => setUnblocking(agent)}
                      >
                        <Unlock />
                        Unblock
                      </Button>
                    ) : (
                      <Button
                        variant="outline"
                        size="sm"
                        className="w-full text-destructive hover:text-destructive"
                        onClick={() => setBlocking(agent)}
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

      <CreateAgentDialog open={creating} onOpenChange={setCreating} />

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
        title={`Unblock ${unblocking?.display_name ?? 'agent'}?`}
        description="The agent will be able to perform money movements again."
        confirmLabel="Unblock agent"
        loading={unblockMutation.isPending}
        onConfirm={() => {
          if (unblocking) unblockMutation.mutate(unblocking.id);
        }}
      />
    </div>
  );
}

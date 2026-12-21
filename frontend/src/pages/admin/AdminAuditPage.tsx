import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FilterX, RefreshCw, ScrollText } from 'lucide-react';
import { AdminPagination } from '@/components/admin/AdminPagination';
import { AdminFilterBar, AdminSearchField } from '@/components/admin/AdminToolbar';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, humanizeToken, shortenReference } from '@/lib/format';
import { adminService } from '@/services/admin';
import type { AdminAuditItem } from '@/types/api';

const PAGE_SIZE = 25;

function auditVariant(action: string): 'success' | 'warning' | 'destructive' | 'info' | 'violet' | 'neutral' {
  if (action.includes('REFUND')) return 'violet';
  if (action.includes('BLOCK')) return 'destructive';
  if (action.includes('LOGIN') || action.includes('CREATED') || action.includes('UPDATED')) {
    return 'info';
  }
  if (action.includes('FAILED') || action.includes('REJECTED')) return 'destructive';
  if (action.includes('APPROVED') || action.includes('COMPLETED')) return 'success';
  return 'neutral';
}

function AuditDetails({ entry }: { entry: AdminAuditItem }) {
  const hasDetails = entry.details && Object.keys(entry.details).length > 0;
  if (!entry.reason && !hasDetails) {
    return <span className="text-xs text-muted-foreground">—</span>;
  }
  return (
    <details className="max-w-md text-xs">
      <summary className="cursor-pointer font-medium text-primary underline-offset-4 hover:underline">
        {entry.reason ? entry.reason : 'View details'}
      </summary>
      {entry.reason ? (
        <p className="mt-1.5 leading-relaxed text-muted-foreground">{entry.reason}</p>
      ) : null}
      {hasDetails ? (
        <pre className="mt-2 max-h-48 overflow-auto rounded-md border border-border/70 bg-muted/30 p-2 font-mono text-[11px] leading-relaxed">
          {JSON.stringify(entry.details, null, 2)}
        </pre>
      ) : null}
    </details>
  );
}

export function AdminAuditPage() {
  useDocumentTitle('Audit log · Admin');
  const [searchInput, setSearchInput] = useState('');
  const search = useDebouncedValue(searchInput.trim(), 250);
  const [actionInput, setActionInput] = useState('');
  const action = useDebouncedValue(actionInput.trim(), 250);
  const [actorRole, setActorRole] = useState('');
  const actorRoleDebounced = useDebouncedValue(actorRole.trim(), 250);
  const [objectType, setObjectType] = useState('');
  const objectTypeDebounced = useDebouncedValue(objectType.trim(), 250);
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    setOffset(0);
  }, [search, action, actorRoleDebounced, objectTypeDebounced, dateFrom, dateTo]);

  const query = useQuery({
    queryKey: [
      'admin',
      'audit',
      { search, action, actorRole: actorRoleDebounced, objectType: objectTypeDebounced, dateFrom, dateTo, offset },
    ],
    queryFn: () =>
      adminService.getAudit({
        search: search || undefined,
        action: action || undefined,
        actor_role: actorRoleDebounced || undefined,
        object_type: objectTypeDebounced || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;
  const hasFilters =
    Boolean(searchInput) ||
    Boolean(actionInput) ||
    Boolean(actorRole) ||
    Boolean(objectType) ||
    Boolean(dateFrom) ||
    Boolean(dateTo);

  const clearFilters = () => {
    setSearchInput('');
    setActionInput('');
    setActorRole('');
    setObjectType('');
    setDateFrom('');
    setDateTo('');
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Audit log"
        description="Immutable record of sensitive actions, staff logins and configuration changes with reasons."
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
          <CardTitle>Audit entries</CardTitle>
          <CardDescription>
            {data ? `${data.total} entr${data.total === 1 ? 'y' : 'ies'} found` : 'Loading audit log…'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AdminFilterBar>
            <AdminSearchField
              id="audit-search"
              label="Search audit log"
              value={searchInput}
              onChange={setSearchInput}
              placeholder="Action, reason, actor role, object"
            />
            <div className="w-full sm:w-40">
              <label htmlFor="audit-action" className="sr-only">
                Action
              </label>
              <Input
                id="audit-action"
                value={actionInput}
                onChange={(event) => setActionInput(event.target.value)}
                placeholder="Action"
              />
            </div>
            <div className="w-full sm:w-36">
              <label htmlFor="audit-role" className="sr-only">
                Actor role
              </label>
              <Input
                id="audit-role"
                value={actorRole}
                onChange={(event) => setActorRole(event.target.value)}
                placeholder="Actor role"
              />
            </div>
            <div className="w-full sm:w-36">
              <label htmlFor="audit-object" className="sr-only">
                Object type
              </label>
              <Input
                id="audit-object"
                value={objectType}
                onChange={(event) => setObjectType(event.target.value)}
                placeholder="Object type"
              />
            </div>
            <div className="w-full sm:w-40">
              <label htmlFor="audit-from" className="sr-only">
                From date
              </label>
              <Input
                id="audit-from"
                type="date"
                aria-label="From date"
                value={dateFrom}
                onChange={(event) => setDateFrom(event.target.value)}
              />
            </div>
            <div className="w-full sm:w-40">
              <label htmlFor="audit-to" className="sr-only">
                To date
              </label>
              <Input
                id="audit-to"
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
            <TableSkeleton rows={7} columns={5} />
          ) : error ? (
            <LoadError
              title="Could not load audit log"
              message={error.message}
              onRetry={() => void query.refetch()}
            />
          ) : !data || data.items.length === 0 ? (
            <EmptyState
              icon={ScrollText}
              title="No audit entries found"
              description="No audit entry matches the current filters."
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
                      <th className="pb-3 pe-4 text-start font-semibold">When</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Actor</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Action</th>
                      <th className="pb-3 pe-4 text-start font-semibold">Object</th>
                      <th className="pb-3 text-start font-semibold">Reason / details</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.items.map((entry) => (
                      <tr key={entry.id}>
                        <td className="whitespace-nowrap py-3.5 pe-4 text-xs text-muted-foreground">
                          {formatDateTime(entry.occurred_at)}
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="text-xs font-medium">{entry.actor_role}</p>
                          <p className="font-mono text-[11px] text-muted-foreground">
                            {entry.actor_id ? shortenReference(entry.actor_id, 6) : 'system'}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <Badge variant={auditVariant(entry.action)}>
                            {humanizeToken(entry.action)}
                          </Badge>
                          <p className="mt-1 font-mono text-[10px] text-muted-foreground">
                            {entry.action}
                          </p>
                        </td>
                        <td className="py-3.5 pe-4">
                          <p className="text-xs font-medium">{entry.object_type}</p>
                          <p className="max-w-40 truncate font-mono text-[11px] text-muted-foreground">
                            {entry.object_id}
                          </p>
                        </td>
                        <td className="py-3.5">
                          <AuditDetails entry={entry} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <ul className="divide-y divide-border/70 lg:hidden">
                {data.items.map((entry) => (
                  <li key={entry.id} className="space-y-2.5 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-start justify-between gap-3">
                      <Badge variant={auditVariant(entry.action)}>
                        {humanizeToken(entry.action)}
                      </Badge>
                      <span className="text-xs text-muted-foreground">
                        {formatDateTime(entry.occurred_at)}
                      </span>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {entry.actor_role}
                      {entry.actor_id ? ` · ${shortenReference(entry.actor_id, 6)}` : ' · system'}
                    </p>
                    <p className="text-xs">
                      <span className="text-muted-foreground">Object:</span> {entry.object_type}{' '}
                      <span className="font-mono">{shortenReference(entry.object_id, 8)}</span>
                    </p>
                    <AuditDetails entry={entry} />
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

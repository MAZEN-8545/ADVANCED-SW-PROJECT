import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  BadgeCheck,
  CheckCircle2,
  Clock3,
  Coins,
  Percent,
  ReceiptText,
  RefreshCw,
  RotateCcw,
  TrendingUp,
  Users,
  XCircle,
} from 'lucide-react';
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
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatDate, formatDateTime } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import { adminService } from '@/services/admin';
import { adminPaths } from '@/routes/paths';
import type { AdminOverview } from '@/types/api';

const RANGE_OPTIONS = [7, 14, 30] as const;

function OverviewTile({
  label,
  value,
  hint,
  icon: Icon,
  tone = 'default',
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon: typeof Users;
  tone?: 'default' | 'success' | 'destructive' | 'warning' | 'violet';
}) {
  const toneClass = {
    default: 'bg-primary/10 text-primary',
    success: 'bg-emerald-50 text-emerald-700',
    destructive: 'bg-rose-50 text-rose-700',
    warning: 'bg-amber-50 text-amber-700',
    violet: 'bg-violet-50 text-violet-700',
  }[tone];
  return (
    <Card>
      <CardContent className="flex items-start justify-between gap-4 p-5">
        <div className="min-w-0">
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {label}
          </p>
          <p className="mt-1.5 truncate text-2xl font-bold tracking-tight tabular-nums">{value}</p>
          {hint ? <p className="mt-1 text-xs text-muted-foreground">{hint}</p> : null}
        </div>
        <span className={`flex size-10 shrink-0 items-center justify-center rounded-xl ${toneClass}`}>
          <Icon className="size-5" aria-hidden="true" />
        </span>
      </CardContent>
    </Card>
  );
}

function OverviewSection({ overview }: { overview: AdminOverview }) {
  return (
    <div className="space-y-6">
      <section aria-label="Platform totals" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <OverviewTile label="Total customers" value={overview.total_customers} icon={Users} />
        <OverviewTile label="Total agents" value={overview.total_agents} icon={BadgeCheck} />
        <OverviewTile
          label="Total payments"
          value={overview.total_payments}
          icon={ReceiptText}
        />
        <OverviewTile
          label="Total transaction value"
          value={formatMoney(overview.total_transaction_value)}
          hint="Completed payments"
          icon={TrendingUp}
          tone="success"
        />
      </section>

      <section aria-label="Payment outcomes" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <OverviewTile
          label="Successful payments"
          value={overview.successful_payments}
          icon={CheckCircle2}
          tone="success"
        />
        <OverviewTile
          label="Failed / rejected"
          value={overview.failed_payments}
          icon={XCircle}
          tone="destructive"
        />
        <OverviewTile
          label="Refunded payments"
          value={overview.refunded_payments}
          icon={RotateCcw}
          tone="violet"
        />
        <OverviewTile
          label="Payments in progress"
          value={overview.pending_payments}
          icon={Clock3}
          tone="warning"
        />
      </section>

      <section aria-label="Revenue and refunds" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <OverviewTile label="Fees earned" value={formatMoney(overview.fees_earned)} icon={Coins} tone="success" />
        <OverviewTile
          label="Agent commissions paid"
          value={formatMoney(overview.commissions_paid)}
          icon={Percent}
          tone="violet"
        />
        <OverviewTile
          label="Refunds pending"
          value={overview.refunds_pending}
          hint="Awaiting support review"
          icon={RotateCcw}
          tone="warning"
        />
        <OverviewTile
          label="Refunds approved"
          value={overview.refunds_approved}
          icon={CheckCircle2}
          tone="success"
        />
      </section>
    </div>
  );
}

export function AdminDashboardPage() {
  useDocumentTitle('Admin dashboard');
  const [days, setDays] = useState<(typeof RANGE_OPTIONS)[number]>(7);

  const overviewQuery = useQuery({
    queryKey: ['admin', 'overview'],
    queryFn: adminService.getOverview,
  });
  const dailyQuery = useQuery({
    queryKey: ['admin', 'stats', 'daily', days],
    queryFn: () => adminService.getDailyStats(days),
  });

  const refreshing = overviewQuery.isFetching || dailyQuery.isFetching;
  const refresh = () => {
    void overviewQuery.refetch();
    void dailyQuery.refetch();
  };

  const overviewError = overviewQuery.isError ? normalizeApiError(overviewQuery.error) : null;
  const dailyError = dailyQuery.isError ? normalizeApiError(dailyQuery.error) : null;
  const totals = dailyQuery.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Operations dashboard"
        description="Live platform totals and daily payment performance grounded in the PayLink database."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={refresh} disabled={refreshing}>
              <RefreshCw className={refreshing ? 'animate-spin' : undefined} />
              Refresh
            </Button>
            <Button asChild size="sm">
              <Link to={adminPaths.payments}>
                <ReceiptText />
                View payments
              </Link>
            </Button>
          </>
        }
      />

      {overviewQuery.isPending ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {Array.from({ length: 8 }).map((_, index) => (
            <Card key={index}>
              <CardContent className="p-5">
                <div className="h-4 w-24 animate-pulse rounded bg-muted" />
                <div className="mt-3 h-8 w-32 animate-pulse rounded bg-muted" />
              </CardContent>
            </Card>
          ))}
        </div>
      ) : overviewError ? (
        <LoadError
          title="Could not load dashboard totals"
          message={overviewError.message}
          onRetry={() => void overviewQuery.refetch()}
        />
      ) : overviewQuery.data ? (
        <OverviewSection overview={overviewQuery.data} />
      ) : null}

      <Card>
        <CardHeader className="gap-4 sm:flex-row sm:items-start sm:justify-between sm:space-y-0">
          <div className="space-y-1.5">
            <CardTitle className="flex items-center gap-2">
              <Activity className="size-4 text-primary" aria-hidden="true" />
              Daily stats
            </CardTitle>
            <CardDescription>
              Completed payment value, fees, commissions and failed outcomes per Cairo business day.
            </CardDescription>
          </div>
          <div className="flex items-center gap-1.5" role="group" aria-label="Daily stats range">
            {RANGE_OPTIONS.map((option) => (
              <Button
                key={option}
                type="button"
                size="sm"
                variant={days === option ? 'default' : 'outline'}
                onClick={() => setDays(option)}
                aria-pressed={days === option}
              >
                {option} days
              </Button>
            ))}
          </div>
        </CardHeader>
        <CardContent>
          {dailyQuery.isPending ? (
            <TableSkeleton rows={6} columns={6} />
          ) : dailyError ? (
            <LoadError
              title="Could not load daily stats"
              message={dailyError.message}
              onRetry={() => void dailyQuery.refetch()}
            />
          ) : totals.length === 0 ? (
            <EmptyState
              icon={AlertTriangle}
              title="No daily stats yet"
              description="Daily totals will appear after payments are processed."
            />
          ) : (
            <>
              <div className="hidden overflow-x-auto lg:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                      <th className="pb-3 pe-4 text-start font-semibold">Day</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Payments</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Value</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Fees earned</th>
                      <th className="pb-3 pe-4 text-end font-semibold">Commissions</th>
                      <th className="pb-3 text-start font-semibold">Failures by biller</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {totals.map((row) => (
                      <tr key={row.day}>
                        <td className="py-3.5 pe-4">
                          <p className="font-medium">{formatDate(row.day)}</p>
                          <p className="text-xs text-muted-foreground">{row.timezone}</p>
                        </td>
                        <td className="py-3.5 pe-4 text-end tabular-nums">{row.payments_count}</td>
                        <td className="py-3.5 pe-4 text-end font-medium tabular-nums">
                          {formatMoney(row.payments_value, row.currency)}
                        </td>
                        <td className="py-3.5 pe-4 text-end tabular-nums">
                          {formatMoney(row.fees_earned, row.currency)}
                        </td>
                        <td className="py-3.5 pe-4 text-end tabular-nums">
                          {formatMoney(row.commissions_paid, row.currency)}
                        </td>
                        <td className="py-3.5">
                          {row.failures_by_biller.length === 0 ? (
                            <span className="text-xs text-muted-foreground">None</span>
                          ) : (
                            <div className="flex flex-wrap gap-1.5">
                              {row.failures_by_biller.map((failure) => (
                                <Badge key={failure.biller_code} variant="destructive">
                                  {failure.biller_code}: {failure.count}
                                </Badge>
                              ))}
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <ul className="divide-y divide-border/70 lg:hidden">
                {totals.map((row) => (
                  <li key={row.day} className="space-y-2 py-4 first:pt-0 last:pb-0">
                    <div className="flex items-center justify-between gap-2">
                      <p className="font-semibold">{formatDate(row.day)}</p>
                      <Badge variant="info">{row.payments_count} payments</Badge>
                    </div>
                    <dl className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <dt className="text-muted-foreground">Value</dt>
                        <dd className="font-medium tabular-nums">
                          {formatMoney(row.payments_value, row.currency)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Fees earned</dt>
                        <dd className="font-medium tabular-nums">
                          {formatMoney(row.fees_earned, row.currency)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Commissions</dt>
                        <dd className="font-medium tabular-nums">
                          {formatMoney(row.commissions_paid, row.currency)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-muted-foreground">Timezone</dt>
                        <dd>{row.timezone}</dd>
                      </div>
                    </dl>
                    {row.failures_by_biller.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {row.failures_by_biller.map((failure) => (
                          <Badge key={failure.biller_code} variant="destructive">
                            {failure.biller_code}: {failure.count}
                          </Badge>
                        ))}
                      </div>
                    ) : null}
                  </li>
                ))}
              </ul>
              <p className="mt-4 text-xs text-muted-foreground">
                Last refreshed {formatDateTime(new Date().toISOString())}
              </p>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

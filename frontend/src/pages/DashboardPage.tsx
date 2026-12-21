import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  CreditCard,
  PlusCircle,
  ReceiptText,
  RefreshCw,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import { CardSkeleton, EmptyState, LoadError } from '@/components/common/States';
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
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { billerNameForCode } from '@/features/billers/catalogMeta';
import { TransactionList } from '@/features/wallet/TransactionList';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime } from '@/lib/format';
import { addMoney, formatMoney } from '@/lib/money';
import { queryKeys } from '@/lib/queryKeys';
import { accountsService } from '@/services/accounts';
import { catalogService } from '@/services/catalog';
import { paymentsService } from '@/services/payments';
import { walletService } from '@/services/wallet';
import { paymentDetailsPath, paths } from '@/routes/paths';

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 17) return 'Good afternoon';
  return 'Good evening';
}

export function DashboardPage() {
  useDocumentTitle('Overview');

  const accountQuery = useQuery({
    queryKey: queryKeys.account,
    queryFn: accountsService.getMe,
  });
  const balanceQuery = useQuery({
    queryKey: queryKeys.walletBalance,
    queryFn: walletService.getBalance,
  });
  const transactionsQuery = useQuery({
    queryKey: queryKeys.walletTransactions(5, 0),
    queryFn: () => walletService.getTransactions(5, 0),
  });
  const paymentsQuery = useQuery({
    queryKey: queryKeys.payments(5, 0),
    queryFn: () => paymentsService.getPayments(5, 0),
  });
  const billersQuery = useQuery({
    queryKey: queryKeys.billers,
    queryFn: catalogService.getBillers,
  });

  const account = accountQuery.data;
  const balance = balanceQuery.data;
  const totalBalance =
    balance && addMoney(balance.available, balance.held) !== null
      ? addMoney(balance.available, balance.held)
      : null;

  const refreshing =
    accountQuery.isFetching ||
    balanceQuery.isFetching ||
    transactionsQuery.isFetching ||
    paymentsQuery.isFetching;

  const refreshAll = () => {
    void accountQuery.refetch();
    void balanceQuery.refetch();
    void transactionsQuery.refetch();
    void paymentsQuery.refetch();
    void billersQuery.refetch();
  };

  const accountError = accountQuery.isError ? normalizeApiError(accountQuery.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title={
          account
            ? `${greeting()}, ${account.display_name}`
            : accountQuery.isPending
              ? 'Overview'
              : 'Overview'
        }
        description="Your wallet balance, quick actions and latest PayLink activity."
        actions={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={refreshAll}
              disabled={refreshing}
            >
              <RefreshCw className={refreshing ? 'animate-spin' : undefined} />
              Refresh
            </Button>
            <Button asChild size="sm">
              <Link to={paths.payBills}>
                <CreditCard />
                Pay a bill
              </Link>
            </Button>
          </>
        }
      />

      {accountError ? (
        <LoadError
          title="Could not load your account"
          message={accountError.message}
          onRetry={() => void accountQuery.refetch()}
        />
      ) : null}

      <section aria-label="Wallet summary" className="grid gap-5 lg:grid-cols-3">
        <Card className="relative overflow-hidden border-slate-800 bg-gradient-to-br from-slate-950 via-slate-900 to-emerald-950 text-white lg:col-span-2">
          <div
            className="pointer-events-none absolute -end-16 -top-20 size-64 rounded-full bg-emerald-500/20 blur-3xl"
            aria-hidden="true"
          />
          <CardContent className="relative flex h-full flex-col justify-between gap-8 p-6 sm:p-7">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-sm font-medium text-slate-300">Available balance</p>
                {balanceQuery.isPending ? (
                  <Skeleton className="mt-3 h-10 w-52 bg-white/10" />
                ) : balanceQuery.isError ? (
                  <p className="mt-2 text-sm text-rose-300">Balance unavailable</p>
                ) : (
                  <p className="mt-2 text-3xl font-bold tracking-tight tabular-nums sm:text-4xl">
                    {formatMoney(balance?.available, balance?.currency)}
                  </p>
                )}
              </div>
              <div className="flex size-11 items-center justify-center rounded-xl bg-white/10 ring-1 ring-white/15">
                <Wallet className="size-5 text-emerald-300" aria-hidden="true" />
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm text-slate-300">
              <span>
                Held:{' '}
                <span className="font-semibold text-white tabular-nums">
                  {balance ? formatMoney(balance.held, balance.currency) : '—'}
                </span>
              </span>
              {totalBalance && balance ? (
                <span>
                  Total:{' '}
                  <span className="font-semibold text-white tabular-nums">
                    {formatMoney(totalBalance, balance.currency)}
                  </span>
                </span>
              ) : null}
              <span className="text-slate-400">Currency: {balance?.currency ?? '—'}</span>
            </div>
            {balanceQuery.isError ? (
              <div className="text-sm">
                <button
                  type="button"
                  className="font-semibold text-emerald-300 underline-offset-4 hover:underline"
                  onClick={() => void balanceQuery.refetch()}
                >
                  Retry loading balance
                </button>
              </div>
            ) : null}
          </CardContent>
        </Card>

        {balanceQuery.isPending ? (
          <CardSkeleton />
        ) : balanceQuery.isError ? (
          <Card className="flex items-center justify-center p-6">
            <LoadError
              title="Balance unavailable"
              message={normalizeApiError(balanceQuery.error).message}
              onRetry={() => void balanceQuery.refetch()}
              className="w-full"
            />
          </Card>
        ) : (
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2">
                <ShieldCheck className="size-4 text-primary" aria-hidden="true" />
                Wallet balances
              </CardTitle>
              <CardDescription>Funds held for payments in progress are separate.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="rounded-lg bg-amber-50/70 p-3.5 ring-1 ring-amber-200/60">
                <p className="text-xs font-medium uppercase tracking-wide text-amber-800">
                  Held balance
                </p>
                <p className="mt-1 text-2xl font-bold tracking-tight text-amber-950 tabular-nums">
                  {formatMoney(balance?.held, balance?.currency)}
                </p>
                <p className="mt-1 text-xs leading-relaxed text-amber-800/80">
                  Reserved while payments are awaiting final confirmation.
                </p>
              </div>
              <dl className="grid grid-cols-2 gap-3 text-sm">
                <div className="rounded-lg border border-border/70 p-3">
                  <dt className="text-xs text-muted-foreground">Currency</dt>
                  <dd className="mt-0.5 font-semibold">{balance?.currency ?? '—'}</dd>
                </div>
                <div className="rounded-lg border border-border/70 p-3">
                  <dt className="text-xs text-muted-foreground">Account status</dt>
                  <dd className="mt-0.5 font-semibold">
                    {account?.status === 'BLOCKED' ? 'Blocked' : 'Active'}
                  </dd>
                </div>
              </dl>
            </CardContent>
          </Card>
        )}
      </section>

      <section aria-label="Quick actions">
        <div className="grid gap-3 sm:grid-cols-3">
          <Link
            to={paths.payBills}
            className="group flex items-center gap-3 rounded-xl border border-border/80 bg-card p-4 shadow-sm transition-colors hover:border-primary/40 hover:bg-accent/40"
          >
            <span className="flex size-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <CreditCard className="size-5" aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-semibold">Pay a bill</span>
              <span className="block text-xs text-muted-foreground">Inquire, review fees, confirm</span>
            </span>
            <ArrowRight
              className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180 rtl:group-hover:-translate-x-0.5"
              aria-hidden="true"
            />
          </Link>
          <Link
            to={paths.wallet}
            className="group flex items-center gap-3 rounded-xl border border-border/80 bg-card p-4 shadow-sm transition-colors hover:border-primary/40 hover:bg-accent/40"
          >
            <span className="flex size-10 items-center justify-center rounded-lg bg-emerald-50 text-emerald-700">
              <PlusCircle className="size-5" aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-semibold">Top up wallet</span>
              <span className="block text-xs text-muted-foreground">Add funds with a card</span>
            </span>
            <ArrowRight
              className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180 rtl:group-hover:-translate-x-0.5"
              aria-hidden="true"
            />
          </Link>
          <Link
            to={paths.payments}
            className="group flex items-center gap-3 rounded-xl border border-border/80 bg-card p-4 shadow-sm transition-colors hover:border-primary/40 hover:bg-accent/40"
          >
            <span className="flex size-10 items-center justify-center rounded-lg bg-sky-50 text-sky-700">
              <ReceiptText className="size-5" aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-semibold">Payment history</span>
              <span className="block text-xs text-muted-foreground">Track every payment</span>
            </span>
            <ArrowRight
              className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180 rtl:group-hover:-translate-x-0.5"
              aria-hidden="true"
            />
          </Link>
        </div>
      </section>

      <section className="grid gap-5 xl:grid-cols-2" aria-label="Recent activity">
        <Card>
          <CardHeader className="flex-row items-start justify-between gap-4 space-y-0">
            <div className="space-y-1.5">
              <CardTitle>Recent transactions</CardTitle>
              <CardDescription>Latest wallet ledger movements.</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm" className="shrink-0">
              <Link to={paths.wallet}>
                View all
                <ArrowRight className="rtl:rotate-180" />
              </Link>
            </Button>
          </CardHeader>
          <CardContent>
            {transactionsQuery.isPending ? (
              <div className="space-y-4">
                {Array.from({ length: 3 }).map((_, index) => (
                  <div key={index} className="flex items-center gap-3">
                    <Skeleton className="size-9 rounded-lg" />
                    <div className="flex-1 space-y-1.5">
                      <Skeleton className="h-4 w-2/3" />
                      <Skeleton className="h-3 w-1/2" />
                    </div>
                    <Skeleton className="h-4 w-20" />
                  </div>
                ))}
              </div>
            ) : transactionsQuery.isError ? (
              <LoadError
                message={normalizeApiError(transactionsQuery.error).message}
                onRetry={() => void transactionsQuery.refetch()}
              />
            ) : transactionsQuery.data.items.length === 0 ? (
              <EmptyState
                icon={Wallet}
                title="No wallet transactions yet"
                description="Your top-ups, holds and payments will appear here."
                action={
                  <Button asChild size="sm">
                    <Link to={paths.wallet}>Top up wallet</Link>
                  </Button>
                }
              />
            ) : (
              <TransactionList
                entries={transactionsQuery.data.items}
                currency={balance?.currency}
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-start justify-between gap-4 space-y-0">
            <div className="space-y-1.5">
              <CardTitle>Recent payments</CardTitle>
              <CardDescription>Your latest bill payments and their status.</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm" className="shrink-0">
              <Link to={paths.payments}>
                View all
                <ArrowRight className="rtl:rotate-180" />
              </Link>
            </Button>
          </CardHeader>
          <CardContent>
            {paymentsQuery.isPending ? (
              <div className="space-y-4">
                {Array.from({ length: 3 }).map((_, index) => (
                  <div key={index} className="flex items-center gap-3">
                    <Skeleton className="size-9 rounded-lg" />
                    <div className="flex-1 space-y-1.5">
                      <Skeleton className="h-4 w-1/2" />
                      <Skeleton className="h-3 w-1/3" />
                    </div>
                    <Skeleton className="h-4 w-20" />
                  </div>
                ))}
              </div>
            ) : paymentsQuery.isError ? (
              <LoadError
                message={normalizeApiError(paymentsQuery.error).message}
                onRetry={() => void paymentsQuery.refetch()}
              />
            ) : paymentsQuery.data.length === 0 ? (
              <EmptyState
                icon={ReceiptText}
                title="No payments yet"
                description="Pay your first bill to see it here."
                action={
                  <Button asChild size="sm">
                    <Link to={paths.payBills}>Pay a bill</Link>
                  </Button>
                }
              />
            ) : (
              <ul className="divide-y divide-border/70">
                {paymentsQuery.data.map((payment) => (
                  <li key={payment.reference}>
                    <Link
                      to={paymentDetailsPath(payment.reference)}
                      className="-mx-2 flex items-center gap-3 rounded-lg px-2 py-3 transition-colors hover:bg-muted/60 first:pt-0 last:pb-0"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium text-foreground">
                          {billerNameForCode(payment.biller_code, billersQuery.data)}
                        </p>
                        <p className="mt-0.5 truncate text-xs text-muted-foreground">
                          {formatDateTime(payment.created_at)}
                        </p>
                      </div>
                      <div className="text-end">
                        <p className="text-sm font-semibold tabular-nums">
                          {formatMoney(payment.total)}
                        </p>
                        <p className="mt-0.5 text-xs text-muted-foreground">
                          Fee {formatMoney(payment.fee)}
                        </p>
                      </div>
                      <StatusBadge status={payment.status} showIcon={false} className="hidden sm:inline-flex" />
                      <StatusBadge status={payment.status} showIcon className="sm:hidden" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </section>

      {accountQuery.isError && !accountError ? (
        <Alert variant="destructive">
          <AlertDescription>Unable to load your account details.</AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}

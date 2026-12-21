import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  Banknote,
  CreditCard,
  MapPin,
  Phone,
  ReceiptText,
  RefreshCw,
  Store,
  Wallet,
} from 'lucide-react';
import { EmptyState, LoadError } from '@/components/common/States';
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
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/features/payments/StatusBadge';
import { TransactionList } from '@/features/wallet/TransactionList';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatDateTime, shortenReference } from '@/lib/format';
import { addMoney, formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import {
  agentAccountsService,
  agentPaymentsService,
  agentWalletService,
} from '@/services/agent';
import { agentPaths, agentPaymentDetailsPath } from '@/routes/paths';

export function AgentOverviewPage() {
  useDocumentTitle('Agent overview');
  const queryKeys = useQueryKeys();

  const accountQuery = useQuery({
    queryKey: queryKeys.account,
    queryFn: agentAccountsService.getMe,
  });
  const balanceQuery = useQuery({
    queryKey: queryKeys.walletBalance,
    queryFn: agentWalletService.getBalance,
  });
  const transactionsQuery = useQuery({
    queryKey: queryKeys.walletTransactions(5, 0),
    queryFn: () => agentWalletService.getTransactions(5, 0),
  });
  const paymentsQuery = useQuery({
    queryKey: queryKeys.payments(5, 0),
    queryFn: () => agentPaymentsService.getPayments(5, 0),
  });

  const account = accountQuery.data;
  const balance = balanceQuery.data;
  const totalBalance = balance ? addMoney(balance.available, balance.held) : null;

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
  };

  const accountError = accountQuery.isError ? normalizeApiError(accountQuery.error) : null;
  const transactions = transactionsQuery.data?.items ?? [];
  const payments = paymentsQuery.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title={account ? `Welcome, ${account.display_name}` : 'Agent overview'}
        description="Top up customers with cash, pay bills from your agent wallet and track your commission."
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
              <Link to={agentPaths.payBills}>
                <CreditCard />
                Pay a bill
              </Link>
            </Button>
          </>
        }
      />

      {accountError ? (
        <LoadError
          title="Could not load your agent profile"
          message={accountError.message}
          onRetry={() => void accountQuery.refetch()}
        />
      ) : null}

      <section aria-label="Wallet and shop summary" className="grid gap-5 lg:grid-cols-3">
        <Card className="relative overflow-hidden border-slate-800 bg-gradient-to-br from-slate-950 via-slate-900 to-teal-950 text-white lg:col-span-2">
          <div
            className="pointer-events-none absolute -end-16 -top-20 size-64 rounded-full bg-teal-500/20 blur-3xl"
            aria-hidden="true"
          />
          <CardContent className="relative flex h-full flex-col justify-between gap-8 p-6 sm:p-7">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-sm font-medium text-slate-300">Agent wallet available</p>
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
                <Wallet className="size-5 text-teal-300" aria-hidden="true" />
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
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="flex size-8 items-center justify-center rounded-lg bg-teal-50 text-teal-700">
                  <Store className="size-4" aria-hidden="true" />
                </span>
                <CardTitle>Shop profile</CardTitle>
              </div>
              {account ? (
                <Badge variant={account.status === 'ACTIVE' ? 'success' : 'warning'}>
                  {account.status === 'ACTIVE' ? 'Active' : 'Blocked'}
                </Badge>
              ) : null}
            </div>
            <CardDescription>Your registered agent terminal details.</CardDescription>
          </CardHeader>
          <CardContent>
            {accountQuery.isPending ? (
              <div className="space-y-3">
                <Skeleton className="h-5 w-40" />
                <Skeleton className="h-4 w-32" />
                <Skeleton className="h-4 w-48" />
              </div>
            ) : account ? (
              <dl className="space-y-3 text-sm">
                <div>
                  <dt className="text-xs text-muted-foreground">Shop</dt>
                  <dd className="mt-0.5 font-medium">{account.shop_name || '—'}</dd>
                  {account.shop_address ? (
                    <dd className="mt-1 flex items-start gap-1.5 text-xs text-muted-foreground">
                      <MapPin className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                      {account.shop_address}
                    </dd>
                  ) : null}
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Terminal code</dt>
                  <dd className="mt-0.5 font-mono text-sm">
                    {account.terminal_code || '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Phone number</dt>
                  <dd className="mt-0.5 flex items-center gap-1.5 text-sm">
                    <Phone className="size-3.5 text-muted-foreground" aria-hidden="true" />
                    {account.phone_number || '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Verification</dt>
                  <dd className="mt-1">
                    <Badge
                      variant={account.verification_level === 'VERIFIED' ? 'success' : 'neutral'}
                    >
                      {account.verification_level === 'VERIFIED' ? 'Verified' : 'Basic'}
                    </Badge>
                  </dd>
                </div>
              </dl>
            ) : null}
          </CardContent>
        </Card>
      </section>

      <section aria-label="Quick actions" className="grid gap-4 sm:grid-cols-3">
        <Link
          to={agentPaths.payBills}
          className="group rounded-xl border border-border bg-card p-4 shadow-sm transition-colors hover:border-primary/40 hover:bg-muted/40"
        >
          <div className="flex items-center justify-between">
            <span className="flex size-9 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <CreditCard className="size-4" aria-hidden="true" />
            </span>
            <ArrowRight className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180" />
          </div>
          <p className="mt-3 text-sm font-semibold">Pay a customer&apos;s bill</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Charge your agent wallet and earn commission on completed payments.
          </p>
        </Link>
        <Link
          to={agentPaths.topUpCash}
          className="group rounded-xl border border-border bg-card p-4 shadow-sm transition-colors hover:border-primary/40 hover:bg-muted/40"
        >
          <div className="flex items-center justify-between">
            <span className="flex size-9 items-center justify-center rounded-lg bg-teal-50 text-teal-700">
              <Banknote className="size-4" aria-hidden="true" />
            </span>
            <ArrowRight className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180" />
          </div>
          <p className="mt-3 text-sm font-semibold">Cash top-up</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Credit a registered customer&apos;s wallet from your available balance.
          </p>
        </Link>
        <Link
          to={agentPaths.wallet}
          className="group rounded-xl border border-border bg-card p-4 shadow-sm transition-colors hover:border-primary/40 hover:bg-muted/40"
        >
          <div className="flex items-center justify-between">
            <span className="flex size-9 items-center justify-center rounded-lg bg-indigo-50 text-indigo-700">
              <Wallet className="size-4" aria-hidden="true" />
            </span>
            <ArrowRight className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180" />
          </div>
          <p className="mt-3 text-sm font-semibold">Open wallet</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Fund your agent wallet and review every ledger transaction.
          </p>
        </Link>
      </section>

      <section className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div className="space-y-1.5">
              <CardTitle>Recent wallet activity</CardTitle>
              <CardDescription>Latest ledger entries on your agent wallet.</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm">
              <Link to={agentPaths.wallet}>View wallet</Link>
            </Button>
          </CardHeader>
          <CardContent>
            {transactionsQuery.isPending ? (
              <div className="space-y-3">
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
              </div>
            ) : transactionsQuery.isError ? (
              <LoadError
                message={normalizeApiError(transactionsQuery.error).message}
                onRetry={() => void transactionsQuery.refetch()}
              />
            ) : transactions.length === 0 ? (
              <EmptyState
                icon={Wallet}
                title="No wallet transactions yet"
                description="Fund your agent wallet to start topping up customers and paying bills."
              />
            ) : (
              <TransactionList
                entries={transactions}
                currency={balance?.currency ?? 'EGP'}
                variant="compact"
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div className="space-y-1.5">
              <CardTitle>Recent payments</CardTitle>
              <CardDescription>Latest bill payments made from your agent wallet.</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm">
              <Link to={agentPaths.payments}>View history</Link>
            </Button>
          </CardHeader>
          <CardContent>
            {paymentsQuery.isPending ? (
              <div className="space-y-3">
                <Skeleton className="h-12 w-full" />
                <Skeleton className="h-12 w-full" />
              </div>
            ) : paymentsQuery.isError ? (
              <LoadError
                message={normalizeApiError(paymentsQuery.error).message}
                onRetry={() => void paymentsQuery.refetch()}
              />
            ) : payments.length === 0 ? (
              <EmptyState
                icon={ReceiptText}
                title="No payments yet"
                description="Pay a customer's bill to see the payment status here."
                action={
                  <Button asChild size="sm">
                    <Link to={agentPaths.payBills}>Pay a bill</Link>
                  </Button>
                }
              />
            ) : (
              <ul className="divide-y divide-border/70">
                {payments.map((payment) => (
                  <li key={payment.reference} className="py-3 first:pt-0 last:pb-0">
                    <Link
                      to={agentPaymentDetailsPath(payment.reference)}
                      className="flex items-center justify-between gap-3 rounded-lg p-1 transition-colors hover:bg-muted/40"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium">{payment.biller_code}</p>
                        <p className="mt-0.5 truncate text-xs text-muted-foreground">
                          {shortenReference(payment.reference, 7)} ·{' '}
                          {formatDateTime(payment.created_at)}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-3">
                        <span className="text-sm font-semibold tabular-nums">
                          {formatMoney(payment.total)}
                        </span>
                        <StatusBadge status={payment.status} showIcon={false} />
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowDownToLine,
  Banknote,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { CardTopUpForm } from '@/features/wallet/CardTopUpForm';
import { TransactionList } from '@/features/wallet/TransactionList';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatMoney } from '@/lib/money';
import { queryKeys } from '@/lib/queryKeys';
import { walletService } from '@/services/wallet';

const PAGE_SIZE = 10;

export function WalletPage() {
  useDocumentTitle('Wallet');
  const [offset, setOffset] = useState(0);

  const balanceQuery = useQuery({
    queryKey: queryKeys.walletBalance,
    queryFn: walletService.getBalance,
  });
  const transactionsQuery = useQuery({
    queryKey: queryKeys.walletTransactions(PAGE_SIZE, offset),
    queryFn: () => walletService.getTransactions(PAGE_SIZE, offset),
  });

  const balance = balanceQuery.data;
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageData = transactionsQuery.data;
  const total = pageData?.total ?? 0;
  const from = total === 0 ? 0 : offset + 1;
  const to = pageData ? Math.min(offset + pageData.items.length, total) : 0;
  const hasPrevious = offset > 0;
  const hasNext = pageData ? offset + PAGE_SIZE < total : false;

  const refresh = () => {
    void balanceQuery.refetch();
    void transactionsQuery.refetch();
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Wallet"
        description="View your balances, top up with a card and review every ledger transaction."
        actions={
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={refresh}
            disabled={balanceQuery.isFetching || transactionsQuery.isFetching}
          >
            <RefreshCw
              className={
                balanceQuery.isFetching || transactionsQuery.isFetching ? 'animate-spin' : undefined
              }
            />
            Refresh
          </Button>
        }
      />

      <section aria-label="Wallet balances" className="grid gap-4 md:grid-cols-3">
        <Card className="relative overflow-hidden border-emerald-900/20 bg-gradient-to-br from-emerald-950 via-slate-900 to-slate-950 text-white">
          <CardContent className="p-6">
            <div className="flex items-center justify-between">
              <p className="text-sm font-medium text-emerald-100/80">Available balance</p>
              <span className="flex size-9 items-center justify-center rounded-lg bg-white/10">
                <Wallet className="size-4 text-emerald-300" aria-hidden="true" />
              </span>
            </div>
            {balanceQuery.isPending ? (
              <Skeleton className="mt-4 h-9 w-44 bg-white/10" />
            ) : balanceQuery.isError ? (
              <p className="mt-4 text-sm text-rose-300">Balance unavailable</p>
            ) : (
              <p className="mt-3 text-3xl font-bold tracking-tight tabular-nums">
                {formatMoney(balance?.available, balance?.currency)}
              </p>
            )}
            <p className="mt-2 text-xs text-emerald-100/70">Ready to spend on bill payments.</p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-6">
            <div className="flex items-center justify-between">
              <p className="text-sm font-medium text-muted-foreground">Held balance</p>
              <span className="flex size-9 items-center justify-center rounded-lg bg-amber-50 text-amber-700">
                <ShieldCheck className="size-4" aria-hidden="true" />
              </span>
            </div>
            {balanceQuery.isPending ? (
              <Skeleton className="mt-4 h-9 w-36" />
            ) : balanceQuery.isError ? (
              <p className="mt-4 text-sm text-destructive">Balance unavailable</p>
            ) : (
              <p className="mt-3 text-3xl font-bold tracking-tight text-amber-800 tabular-nums">
                {formatMoney(balance?.held, balance?.currency)}
              </p>
            )}
            <p className="mt-2 text-xs text-muted-foreground">
              Reserved while payments await confirmation.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-6">
            <div className="flex items-center justify-between">
              <p className="text-sm font-medium text-muted-foreground">Wallet currency</p>
              <span className="flex size-9 items-center justify-center rounded-lg bg-sky-50 text-sky-700">
                <Banknote className="size-4" aria-hidden="true" />
              </span>
            </div>
            {balanceQuery.isPending ? (
              <Skeleton className="mt-4 h-9 w-24" />
            ) : (
              <p className="mt-3 text-3xl font-bold tracking-tight">{balance?.currency ?? '—'}</p>
            )}
            <p className="mt-2 text-xs text-muted-foreground">
              All balances are ledger-derived decimal amounts.
            </p>
          </CardContent>
        </Card>
      </section>

      {balanceQuery.isError ? (
        <LoadError
          title="Could not load your balance"
          message={normalizeApiError(balanceQuery.error).message}
          onRetry={() => void balanceQuery.refetch()}
        />
      ) : null}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <div className="order-2 space-y-6 xl:order-1">
          <Card>
            <CardHeader className="flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div className="space-y-1.5">
                <CardTitle>Transaction history</CardTitle>
                <CardDescription>
                  {pageData
                    ? total === 0
                      ? 'No transactions yet.'
                      : `Showing ${from}–${to} of ${total} entries · Page ${page}`
                    : 'Ledger entries for your wallet, newest first.'}
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent>
              {transactionsQuery.isPending ? (
                <TableSkeleton rows={5} columns={4} />
              ) : transactionsQuery.isError ? (
                <LoadError
                  message={normalizeApiError(transactionsQuery.error).message}
                  onRetry={() => void transactionsQuery.refetch()}
                />
              ) : (pageData?.items ?? []).length === 0 ? (
                <EmptyState
                  icon={ArrowDownToLine}
                  title={offset > 0 ? 'No transactions on this page' : 'No wallet transactions yet'}
                  description={
                    offset > 0
                      ? 'You have reached the end of your wallet history.'
                      : 'Top up your wallet to create your first ledger entry.'
                  }
                  action={
                    offset > 0 ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                      >
                        <ChevronLeft className="rtl:rotate-180" />
                        Previous page
                      </Button>
                    ) : undefined
                  }
                />
              ) : (
                <>
                  <TransactionList
                    entries={pageData?.items ?? []}
                    currency={balance?.currency}
                    variant="full"
                  />
                  {total > PAGE_SIZE ? (
                    <div className="mt-5 flex items-center justify-between gap-3 border-t border-border/70 pt-4">
                      <p className="text-xs text-muted-foreground">
                        Page {page} of {Math.max(1, Math.ceil(total / PAGE_SIZE))}
                      </p>
                      <div className="flex items-center gap-2">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={!hasPrevious}
                          onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                        >
                          <ChevronLeft className="rtl:rotate-180" />
                          Previous
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={!hasNext}
                          onClick={() => setOffset(offset + PAGE_SIZE)}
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

        <div className="order-1 space-y-5 xl:order-2">
          <CardTopUpForm currency={balance?.currency ?? 'EGP'} />

          <Card className="border-dashed">
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2 text-sm">
                <AlertCircle className="size-4 text-muted-foreground" aria-hidden="true" />
                Agent cash top-up
              </CardTitle>
            </CardHeader>
            <CardContent>
              <Alert variant="default" className="border-none bg-muted/50 p-0 shadow-none [&>svg]:hidden">
                <AlertTitle className="text-sm">Top up with cash at an agent</AlertTitle>
                <AlertDescription className="text-xs leading-relaxed text-muted-foreground">
                  Agent cash top-ups are initiated by an authorised PayLink agent from their agent
                  account. Customer accounts cannot credit themselves through the agent-cash
                  endpoint. Visit a PayLink agent shop and provide your registered phone number.
                </AlertDescription>
              </Alert>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}

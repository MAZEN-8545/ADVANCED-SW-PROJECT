import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Info, Wallet } from 'lucide-react';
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
import { CashTopUpForm } from '@/features/agent/CashTopUpForm';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { agentWalletService } from '@/services/agent';
import { agentPaths } from '@/routes/paths';

export function AgentCashTopUpPage() {
  useDocumentTitle('Cash top-up');
  const queryKeys = useQueryKeys();
  const balanceQuery = useQuery({
    queryKey: queryKeys.walletBalance,
    queryFn: agentWalletService.getBalance,
  });
  const balance = balanceQuery.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Cash top-up"
        description="Collect physical cash from a customer and credit their PayLink wallet from your agent wallet."
        actions={
          <Button asChild variant="outline" size="sm">
            <Link to={agentPaths.wallet}>
              <Wallet />
              Agent wallet
            </Link>
          </Button>
        }
      />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <CashTopUpForm currency={balance?.currency ?? 'EGP'} />

        <div className="space-y-5">
          <Card>
            <CardHeader>
              <CardTitle>Agent wallet available</CardTitle>
              <CardDescription>
                The customer top-up amount is debited from this balance.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {balanceQuery.isPending ? (
                <Skeleton className="h-9 w-44" />
              ) : balanceQuery.isError ? (
                <p className="text-sm text-destructive">Balance unavailable</p>
              ) : (
                <p className="text-3xl font-bold tracking-tight tabular-nums">
                  {formatMoney(balance?.available, balance?.currency)}
                </p>
              )}
              <p className="mt-2 text-xs text-muted-foreground">
                Held funds:{' '}
                <span className="font-medium tabular-nums">
                  {balance ? formatMoney(balance.held, balance.currency) : '—'}
                </span>
              </p>
            </CardContent>
          </Card>

          <Alert variant="info">
            <Info />
            <AlertDescription className="text-xs leading-relaxed">
              The customer must already have an active PayLink customer account with the phone
              number you enter. Top-ups are atomic: your wallet is debited and the customer wallet
              is credited in the same transaction, with no fee. If your available balance is too
              low, the top-up is rejected and no money moves.
            </AlertDescription>
          </Alert>
        </div>
      </div>
    </div>
  );
}

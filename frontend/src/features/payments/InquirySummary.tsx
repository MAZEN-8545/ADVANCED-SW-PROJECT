import { AlertTriangle, Clock3, Lock, ShieldCheck } from 'lucide-react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { formatCountdown, useCountdown } from '@/hooks/useCountdown';
import { formatDateTime } from '@/lib/format';
import { formatMoney } from '@/lib/money';
import type { InquiryResponse } from '@/types/api';

export function InquirySummary({
  inquiry,
  billerName,
  serviceName,
  identifierSummary,
  errorMessage,
  quoteStale = false,
  onConfirm,
  isConfirming,
  onRefreshQuote,
  isRefreshingQuote,
}: {
  inquiry: InquiryResponse;
  billerName: string;
  serviceName: string;
  identifierSummary: { label: string; value: string }[];
  errorMessage: string | null;
  quoteStale?: boolean;
  onConfirm: () => void;
  isConfirming: boolean;
  onRefreshQuote: () => void;
  isRefreshingQuote: boolean;
}) {
  const remaining = useCountdown(inquiry.expires_at);
  const expired = remaining <= 0;
  const needsFreshQuote = expired || quoteStale;
  const currency = inquiry.currency ?? 'EGP';

  return (
    <Card className="xl:sticky xl:top-6">
      <CardHeader>
        <div className="flex items-center gap-2">
          <span className="flex size-8 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <ShieldCheck className="size-4" aria-hidden="true" />
          </span>
          <CardTitle>Review before paying</CardTitle>
        </div>
        <CardDescription>
          {billerName} · {serviceName}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="space-y-1 rounded-lg bg-muted/60 p-3.5 text-sm">
          {inquiry.customer_name ? (
            <div className="flex items-center justify-between gap-3">
              <span className="text-muted-foreground">Customer name</span>
              <span className="text-end font-medium">{inquiry.customer_name}</span>
            </div>
          ) : null}
          {identifierSummary.map((item) => (
            <div key={item.label} className="flex items-center justify-between gap-3">
              <span className="text-muted-foreground">{item.label}</span>
              <span className="font-medium">{item.value}</span>
            </div>
          ))}
          <div className="flex items-center justify-between gap-3 pt-1">
            <span className="text-muted-foreground">Inquiry reference</span>
            <span className="font-mono text-xs">{inquiry.reference.slice(0, 8)}…</span>
          </div>
        </div>

        <dl className="space-y-2.5 text-sm">
          <div className="flex items-center justify-between gap-4">
            <dt className="text-muted-foreground">Bill amount</dt>
            <dd className="font-medium tabular-nums">{formatMoney(inquiry.amount, currency)}</dd>
          </div>
          <div className="flex items-center justify-between gap-4">
            <dt className="text-muted-foreground">Service fee</dt>
            <dd className="font-medium tabular-nums">{formatMoney(inquiry.fee, currency)}</dd>
          </div>
          <Separator />
          <div className="flex items-center justify-between gap-4 text-base">
            <dt className="font-semibold">Total payable</dt>
            <dd className="font-bold tabular-nums">{formatMoney(inquiry.total, currency)}</dd>
          </div>
        </dl>

        <div
          className={
            needsFreshQuote
              ? 'flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800'
              : remaining <= 60
                ? 'flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-800'
                : 'flex items-center gap-2 rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground'
          }
        >
          <Clock3 className="size-3.5 shrink-0" aria-hidden="true" />
          {expired ? (
            <span>This quote expired. Request a fresh quote before paying.</span>
          ) : quoteStale ? (
            <span>The bill changed since this quote. Request a fresh quote before paying.</span>
          ) : (
            <span>
              Quote valid for <strong className="tabular-nums">{formatCountdown(remaining)}</strong>{' '}
              · expires {formatDateTime(inquiry.expires_at)}
            </span>
          )}
        </div>

        {errorMessage ? (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertDescription>{errorMessage}</AlertDescription>
          </Alert>
        ) : null}

        {needsFreshQuote ? (
          <Button
            type="button"
            className="w-full"
            onClick={onRefreshQuote}
            loading={isRefreshingQuote}
          >
            Request a fresh quote
          </Button>
        ) : (
          <Button
            type="button"
            className="w-full"
            size="lg"
            onClick={onConfirm}
            loading={isConfirming}
            disabled={isConfirming || isRefreshingQuote}
          >
            {isConfirming ? 'Confirming payment…' : `Confirm payment · ${formatMoney(inquiry.total, currency)}`}
          </Button>
        )}

        <Alert variant="info">
          <Lock />
          <AlertDescription className="text-xs leading-relaxed">
            Confirming reserves the total from your available balance, then sends the payment to
            the biller. A duplicate confirmation request with the same idempotency key returns the
            same payment and cannot charge you twice.
          </AlertDescription>
        </Alert>
      </CardContent>
    </Card>
  );
}

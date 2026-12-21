import {
  ArrowDownLeft,
  ArrowUpRight,
  Coins,
  Lock,
  Unlock,
  Wallet,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { formatDateTime, shortenReference } from '@/lib/format';
import { cn } from '@/lib/cn';
import { formatSignedMoney, isZeroDecimal, parseDecimalToCents } from '@/lib/money';
import type { LedgerEntry } from '@/types/api';
import { isCreditEntry, ledgerTypeLabel } from './ledger';

function LedgerIcon({ type }: { type: LedgerEntry['type'] }) {
  const classes = cn(
    'size-4',
    isCreditEntry(type) ? 'text-emerald-600' : type === 'PAYMENT_HOLD' ? 'text-amber-600' : 'text-slate-600',
  );
  switch (type) {
    case 'TOP_UP':
    case 'REFUND':
      return <ArrowDownLeft className={classes} aria-hidden="true" />;
    case 'PAYMENT_HOLD':
      return <Lock className={classes} aria-hidden="true" />;
    case 'HOLD_RELEASE':
      return <Unlock className={classes} aria-hidden="true" />;
    case 'COMMISSION_CREDIT':
    case 'COMMISSION_DEBIT':
      return <Coins className={classes} aria-hidden="true" />;
    case 'PAYMENT_CAPTURE':
    case 'FEE_INCOME':
      return <ArrowUpRight className={classes} aria-hidden="true" />;
    default:
      return <Wallet className={classes} aria-hidden="true" />;
  }
}

function deltaColor(value: string): string {
  const cents = parseDecimalToCents(value);
  if (cents === null || cents === 0n) return 'text-muted-foreground';
  return cents > 0n ? 'text-emerald-700' : 'text-rose-700';
}

function DeltaValue({ value, label }: { value: string; label?: string }) {
  if (isZeroDecimal(value)) return null;
  return (
    <div className="text-end">
      <p className={cn('text-sm font-semibold tabular-nums', deltaColor(value))}>
        {formatSignedMoney(value)}
      </p>
      {label ? <p className="text-[11px] text-muted-foreground">{label}</p> : null}
    </div>
  );
}

export function LedgerDelta({
  entry,
  currency = 'EGP',
}: {
  entry: LedgerEntry;
  currency?: string;
}) {
  const hasAvailable = !isZeroDecimal(entry.available_delta);
  const hasHeld = !isZeroDecimal(entry.held_delta);
  const format = (value: string) => {
    const cents = parseDecimalToCents(value);
    return formatSignedMoney(value, currency) + (cents === null ? '' : '');
  };

  if (hasAvailable && hasHeld) {
    return (
      <div className="space-y-0.5 text-end">
        <p className={cn('text-sm font-semibold tabular-nums', deltaColor(entry.available_delta))}>
          {format(entry.available_delta)}
          <span className="ms-1 text-[11px] font-normal text-muted-foreground">available</span>
        </p>
        <p className={cn('text-xs font-medium tabular-nums', deltaColor(entry.held_delta))}>
          {format(entry.held_delta)}
          <span className="ms-1 text-[11px] font-normal text-muted-foreground">held</span>
        </p>
      </div>
    );
  }
  if (hasAvailable) return <DeltaValue value={entry.available_delta} label="available" />;
  if (hasHeld) return <DeltaValue value={entry.held_delta} label="held" />;
  return <span className="text-sm text-muted-foreground">—</span>;
}

export function TransactionList({
  entries,
  currency = 'EGP',
  variant = 'compact',
}: {
  entries: LedgerEntry[];
  currency?: string;
  variant?: 'compact' | 'full';
}) {
  if (variant === 'compact') {
    return (
      <ul className="divide-y divide-border/70">
        {entries.map((entry) => (
          <li key={entry.id} className="flex items-center gap-3 py-3 first:pt-0 last:pb-0">
            <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
              <LedgerIcon type={entry.type} />
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-foreground">
                {entry.description || ledgerTypeLabel(entry.type)}
              </p>
              <p className="mt-0.5 truncate text-xs text-muted-foreground">
                {ledgerTypeLabel(entry.type)} · {formatDateTime(entry.created_at)}
                {entry.reference ? ` · ${shortenReference(entry.reference, 6)}` : ''}
              </p>
            </div>
            <LedgerDelta entry={entry} currency={currency} />
          </li>
        ))}
      </ul>
    );
  }

  return (
    <>
      <div className="hidden overflow-x-auto md:block">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border/70 text-start text-xs uppercase tracking-wide text-muted-foreground">
              <th className="pb-3 pe-4 text-start font-semibold">Transaction</th>
              <th className="pb-3 pe-4 text-start font-semibold">Type</th>
              <th className="pb-3 pe-4 text-start font-semibold">Reference</th>
              <th className="pb-3 pe-4 text-end font-semibold">Available</th>
              <th className="pb-3 pe-4 text-end font-semibold">Held</th>
              <th className="pb-3 text-end font-semibold">Date</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border/60">
            {entries.map((entry) => (
              <tr key={entry.id} className="align-middle">
                <td className="py-3.5 pe-4">
                  <div className="flex items-center gap-3">
                    <div className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted">
                      <LedgerIcon type={entry.type} />
                    </div>
                    <span className="font-medium text-foreground">
                      {entry.description || ledgerTypeLabel(entry.type)}
                    </span>
                  </div>
                </td>
                <td className="py-3.5 pe-4">
                  <Badge variant="neutral">{ledgerTypeLabel(entry.type)}</Badge>
                </td>
                <td className="py-3.5 pe-4 font-mono text-xs text-muted-foreground">
                  {entry.reference ? shortenReference(entry.reference, 8) : '—'}
                </td>
                <td
                  className={cn(
                    'py-3.5 pe-4 text-end font-semibold tabular-nums',
                    deltaColor(entry.available_delta),
                  )}
                >
                  {isZeroDecimal(entry.available_delta)
                    ? '—'
                    : formatSignedMoney(entry.available_delta, currency)}
                </td>
                <td
                  className={cn(
                    'py-3.5 pe-4 text-end font-semibold tabular-nums',
                    deltaColor(entry.held_delta),
                  )}
                >
                  {isZeroDecimal(entry.held_delta)
                    ? '—'
                    : formatSignedMoney(entry.held_delta, currency)}
                </td>
                <td className="py-3.5 text-end text-xs text-muted-foreground">
                  {formatDateTime(entry.created_at)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <ul className="divide-y divide-border/70 md:hidden">
        {entries.map((entry) => (
          <li key={entry.id} className="flex items-start gap-3 py-3.5 first:pt-0 last:pb-0">
            <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
              <LedgerIcon type={entry.type} />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-foreground">
                {entry.description || ledgerTypeLabel(entry.type)}
              </p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {ledgerTypeLabel(entry.type)} · {formatDateTime(entry.created_at)}
              </p>
              {entry.reference ? (
                <p className="mt-0.5 break-all font-mono text-[11px] text-muted-foreground">
                  {entry.reference}
                </p>
              ) : null}
            </div>
            <LedgerDelta entry={entry} currency={currency} />
          </li>
        ))}
      </ul>
    </>
  );
}

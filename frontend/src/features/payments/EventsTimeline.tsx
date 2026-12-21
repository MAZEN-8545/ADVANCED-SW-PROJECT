import { ArrowRight, Circle } from 'lucide-react';
import { formatDateTime, humanizeToken } from '@/lib/format';
import { cn } from '@/lib/cn';
import type { PaymentEvent, PaymentStatus } from '@/types/api';
import { getPaymentStatusInfo } from './status';
import { StatusBadge, StatusIcon } from './StatusBadge';

const dotColor: Record<string, string> = {
  success: 'bg-emerald-500',
  warning: 'bg-amber-500',
  destructive: 'bg-rose-500',
  info: 'bg-sky-500',
  violet: 'bg-violet-500',
  neutral: 'bg-slate-400',
};

function eventTitle(event: PaymentEvent): string {
  switch (event.kind) {
    case 'STATUS_CHANGE':
      return 'Status changed';
    case 'BILLER_CALL':
      return 'Sent to biller';
    case 'BILLER_RESULT':
      return 'Biller response received';
    case 'BILLER_RESULT_IGNORED':
      return 'Late biller response ignored';
    case 'REFUND_REQUESTED':
      return 'Refund requested';
    case 'REFUND_APPROVED':
      return 'Refund approved';
    default:
      return humanizeToken(event.kind);
  }
}

export function EventsTimeline({ events }: { events: PaymentEvent[] }) {
  if (events.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-border bg-muted/30 px-4 py-6 text-center text-sm text-muted-foreground">
        No payment events have been recorded yet.
      </p>
    );
  }

  return (
    <ol className="relative space-y-0">
      {events.map((event, index) => {
        const status = (event.to_status ?? event.from_status) as PaymentStatus | null;
        const info = status ? getPaymentStatusInfo(status) : null;
        const last = index === events.length - 1;
        return (
          <li key={`${event.kind}-${event.occurred_at}-${index}`} className="relative flex gap-4 pb-6 last:pb-0">
            {!last ? (
              <span
                className="absolute start-[15px] top-8 h-[calc(100%-1.5rem)] w-px bg-border"
                aria-hidden="true"
              />
            ) : null}
            <span className="relative z-10 mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full border border-border bg-card shadow-sm">
              {status ? (
                <StatusIcon status={status} className="size-4" />
              ) : (
                <Circle className="size-3 fill-slate-400 text-slate-400" aria-hidden="true" />
              )}
            </span>
            <div className="min-w-0 flex-1 rounded-lg border border-border/70 bg-card p-3.5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold text-foreground">{eventTitle(event)}</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    {formatDateTime(event.occurred_at)} · Source: {humanizeToken(event.source)}
                  </p>
                </div>
                {event.to_status ? (
                  <StatusBadge status={event.to_status} showIcon={false} />
                ) : null}
              </div>

              {event.from_status && event.to_status ? (
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                  <span
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-medium',
                      event.from_status
                        ? 'border-border bg-muted/60 text-muted-foreground'
                        : 'border-border',
                    )}
                  >
                    <span
                      className={cn(
                        'size-1.5 rounded-full',
                        dotColor[getPaymentStatusInfo(event.from_status).variant],
                      )}
                      aria-hidden="true"
                    />
                    {getPaymentStatusInfo(event.from_status).label}
                  </span>
                  <ArrowRight className="size-3.5 text-muted-foreground rtl:rotate-180" aria-hidden="true" />
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-muted/60 px-2 py-0.5 font-medium text-foreground">
                    <span
                      className={cn(
                        'size-1.5 rounded-full',
                        info ? dotColor[info.variant] : 'bg-slate-400',
                      )}
                      aria-hidden="true"
                    />
                    {event.to_status ? getPaymentStatusInfo(event.to_status).label : '—'}
                  </span>
                </div>
              ) : null}

              {event.reason ? (
                <p className="mt-2.5 rounded-md bg-muted/50 px-2.5 py-1.5 text-xs leading-relaxed text-muted-foreground">
                  <span className="font-medium text-foreground">Reason:</span> {event.reason}
                </p>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

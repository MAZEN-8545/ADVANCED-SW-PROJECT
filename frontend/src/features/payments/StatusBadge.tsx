import { AlertTriangle, CheckCircle2, Clock3, RotateCcw, XCircle } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/cn';
import type { PaymentStatus } from '@/types/api';
import { getPaymentStatusInfo } from './status';

const dotTone: Record<string, string> = {
  success: 'bg-emerald-500',
  warning: 'bg-amber-500',
  destructive: 'bg-rose-500',
  info: 'bg-sky-500',
  violet: 'bg-violet-500',
  neutral: 'bg-slate-400',
};

const iconTone: Record<string, string> = {
  success: 'text-emerald-600',
  warning: 'text-amber-600',
  destructive: 'text-rose-600',
  info: 'text-sky-600',
  violet: 'text-violet-600',
  neutral: 'text-slate-500',
};

export function StatusIcon({ status, className }: { status: PaymentStatus; className?: string }) {
  const info = getPaymentStatusInfo(status);
  const classes = cn('size-4', iconTone[info.variant], className);
  switch (status) {
    case 'Completed':
      return <CheckCircle2 className={classes} aria-hidden="true" />;
    case 'Unknown':
      return <AlertTriangle className={classes} aria-hidden="true" />;
    case 'Refunded':
      return <RotateCcw className={classes} aria-hidden="true" />;
    case 'Failed':
    case 'Rejected':
      return <XCircle className={classes} aria-hidden="true" />;
    default:
      return <Clock3 className={classes} aria-hidden="true" />;
  }
}

export function StatusBadge({
  status,
  showIcon = true,
  className,
}: {
  status: PaymentStatus;
  showIcon?: boolean;
  className?: string;
}) {
  const info = getPaymentStatusInfo(status);
  return (
    <Badge variant={info.variant} className={className}>
      {showIcon ? (
        <StatusIcon status={status} className="size-3.5" />
      ) : (
        <span className={cn('size-1.5 rounded-full', dotTone[info.variant])} aria-hidden="true" />
      )}
      {info.label}
    </Badge>
  );
}

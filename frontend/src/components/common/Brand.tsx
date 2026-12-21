import { Link } from 'react-router-dom';
import { Zap } from 'lucide-react';
import { cn } from '@/lib/cn';
import { paths } from '@/routes/paths';

export function BrandMark({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        'flex size-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-400 to-teal-600 text-white shadow-sm',
        className,
      )}
      aria-hidden="true"
    >
      <Zap className="size-5 fill-current" strokeWidth={2.2} />
    </div>
  );
}

export function BrandLink({
  dark = false,
  subtitle,
  onClick,
  className,
}: {
  dark?: boolean;
  subtitle?: string;
  onClick?: () => void;
  className?: string;
}) {
  return (
    <Link
      to={paths.dashboard}
      onClick={onClick}
      className={cn('inline-flex items-center gap-2.5 rounded-lg', className)}
    >
      <BrandMark />
      <span className="flex flex-col leading-tight">
        <span className={cn('text-lg font-bold tracking-tight', dark ? 'text-white' : 'text-foreground')}>
          PayLink
        </span>
        {subtitle ? (
          <span className={cn('text-[11px] font-medium', dark ? 'text-slate-400' : 'text-muted-foreground')}>
            {subtitle}
          </span>
        ) : null}
      </span>
    </Link>
  );
}

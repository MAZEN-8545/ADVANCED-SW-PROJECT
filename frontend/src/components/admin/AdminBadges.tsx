import { Badge } from '@/components/ui/badge';
import type { AccountStatus } from '@/types/api';

export function AccountStatusBadge({
  status,
  blockReason,
  blockedUntil,
}: {
  status: AccountStatus;
  blockReason?: string | null;
  blockedUntil?: string | null;
}) {
  const blocked = status === 'BLOCKED';
  return (
    <div className="inline-flex flex-col gap-1">
      <Badge variant={blocked ? 'destructive' : 'success'}>
        {blocked ? 'Blocked' : 'Active'}
      </Badge>
      {blocked && blockReason ? (
        <span className="max-w-48 text-[11px] leading-snug text-muted-foreground">
          {blockReason}
          {blockedUntil ? ` · until ${blockedUntil}` : ''}
        </span>
      ) : null}
    </div>
  );
}

export function ActiveBadge({ active }: { active: boolean }) {
  return (
    <Badge variant={active ? 'success' : 'neutral'}>{active ? 'Active' : 'Inactive'}</Badge>
  );
}

export function RefundStateBadge({
  requested,
  approved,
}: {
  requested: boolean;
  approved: boolean;
}) {
  if (approved) return <Badge variant="success">Approved</Badge>;
  if (requested) return <Badge variant="warning">Pending review</Badge>;
  return <Badge variant="neutral">Not requested</Badge>;
}

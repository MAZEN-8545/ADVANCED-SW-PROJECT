import { useEffect, useState } from 'react';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { AccountBlockPayload } from '@/types/api';

export function BlockAccountDialog({
  open,
  onOpenChange,
  accountName,
  loading,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  accountName: string;
  loading: boolean;
  onConfirm: (payload: AccountBlockPayload) => void;
}) {
  const [reason, setReason] = useState('');
  const [blockedUntil, setBlockedUntil] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setReason('');
      setBlockedUntil('');
      setError(null);
    }
  }, [open]);

  const submit = () => {
    const trimmed = reason.trim();
    if (!trimmed) {
      setError('A block reason is required and recorded in the audit log.');
      return;
    }
    if (trimmed.length > 200) {
      setError('Block reason must be at most 200 characters.');
      return;
    }
    let until: string | null = null;
    if (blockedUntil) {
      const parsed = new Date(blockedUntil);
      if (Number.isNaN(parsed.getTime())) {
        setError('Enter a valid temporary block end time.');
        return;
      }
      until = parsed.toISOString();
    }
    setError(null);
    onConfirm({ reason: trimmed, blocked_until: until });
  };

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Block ${accountName}?`}
      description="Blocked accounts cannot perform money movements. The reason is stored in the audit log."
      confirmLabel="Block account"
      onConfirm={submit}
      loading={loading}
      destructive
    >
      <div className="space-y-2">
        <Label htmlFor="block-reason">Reason</Label>
        <Input
          id="block-reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          placeholder="e.g. Suspicious activity review"
          maxLength={200}
          aria-invalid={error ? true : undefined}
        />
      </div>
      <div className="space-y-2">
        <Label htmlFor="blocked-until">Temporary block until (optional)</Label>
        <Input
          id="blocked-until"
          type="datetime-local"
          value={blockedUntil}
          onChange={(event) => setBlockedUntil(event.target.value)}
        />
        <p className="text-xs text-muted-foreground">Leave empty for an indefinite block.</p>
      </div>
      {error ? (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      ) : null}
    </ConfirmDialog>
  );
}

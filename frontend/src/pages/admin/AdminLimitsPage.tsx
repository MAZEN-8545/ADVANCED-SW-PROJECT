import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Edit3, RefreshCw, ShieldAlert, Timer, Wallet } from 'lucide-react';
import { LoadError, TableSkeleton } from '@/components/common/States';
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
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useAdminToast } from '@/features/admin/AdminToastProvider';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { adminService } from '@/services/admin';
import type { AdminLimitsResponse } from '@/types/api';

const DECIMAL_PATTERN = /^(?:0|[1-9]\d*)(?:\.\d+)?$/;

function decimalError(value: string, label: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return `${label} is required.`;
  if (!DECIMAL_PATTERN.test(trimmed)) {
    return `${label} must be a non-negative decimal string.`;
  }
  return null;
}

function positiveIntegerError(value: string, label: string): string | null {
  const parsed = Number(value);
  if (!value.trim() || !Number.isInteger(parsed) || parsed <= 0) {
    return `${label} must be a positive whole number.`;
  }
  return null;
}

function DailyLimitDialog({
  open,
  onOpenChange,
  level,
  currentAmount,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  level: 'basic' | 'verified';
  currentAmount: string;
  loading: boolean;
  onSubmit: (reason: string, amount: string) => Promise<boolean>;
}) {
  const [amount, setAmount] = useState(currentAmount);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setAmount(currentAmount);
      setReason('');
      setError(null);
    }
  }, [open, currentAmount]);

  const submit = () => {
    if (!reason.trim()) {
      setError('An audit reason is required.');
      return;
    }
    const amountError = decimalError(amount, 'Daily limit');
    if (amountError) {
      setError(amountError);
      return;
    }
    setError(null);
    void onSubmit(reason.trim(), amount.trim()).then((ok) => {
      if (ok) onOpenChange(false);
    });
  };

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(next) => {
        if (!next && loading) return;
        onOpenChange(next);
      }}
      title={`Edit ${level} daily limit`}
      description="Set the daily cumulative payment limit for this verification level."
      confirmLabel="Save daily limit"
      onConfirm={submit}
      loading={loading}
    >
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor={`daily-limit-${level}`}>Daily limit (EGP)</Label>
          <Input
            id={`daily-limit-${level}`}
            inputMode="decimal"
            value={amount}
            onChange={(event) => setAmount(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`daily-reason-${level}`}>Audit reason</Label>
          <Input
            id={`daily-reason-${level}`}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={200}
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

function SinglePaymentDialog({
  open,
  onOpenChange,
  min,
  max,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  min: string;
  max: string;
  loading: boolean;
  onSubmit: (reason: string, nextMin: string, nextMax: string) => Promise<boolean>;
}) {
  const [minValue, setMinValue] = useState(min);
  const [maxValue, setMaxValue] = useState(max);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setMinValue(min);
      setMaxValue(max);
      setReason('');
      setError(null);
    }
  }, [open, min, max]);

  const submit = () => {
    if (!reason.trim()) {
      setError('An audit reason is required.');
      return;
    }
    const minError = decimalError(minValue, 'Minimum amount');
    const maxError = decimalError(maxValue, 'Maximum amount');
    if (minError || maxError) {
      setError(minError ?? maxError);
      return;
    }
    if (Number(minValue) > Number(maxValue)) {
      setError('Minimum bill amount cannot exceed the maximum.');
      return;
    }
    setError(null);
    void onSubmit(reason.trim(), minValue.trim(), maxValue.trim()).then((ok) => {
      if (ok) onOpenChange(false);
    });
  };

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(next) => {
        if (!next && loading) return;
        onOpenChange(next);
      }}
      title="Edit single-payment limits"
      description="Global minimum and maximum bill amount (fee excluded)."
      confirmLabel="Save single-payment limits"
      onConfirm={submit}
      loading={loading}
    >
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="single-min">Minimum bill amount (EGP)</Label>
            <Input
              id="single-min"
              inputMode="decimal"
              value={minValue}
              onChange={(event) => setMinValue(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="single-max">Maximum bill amount (EGP)</Label>
            <Input
              id="single-max"
              inputMode="decimal"
              value={maxValue}
              onChange={(event) => setMaxValue(event.target.value)}
            />
          </div>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="single-reason">Audit reason</Label>
          <Input
            id="single-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={200}
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

function VelocityDialog({
  open,
  onOpenChange,
  velocity,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  velocity: AdminLimitsResponse['velocity'];
  loading: boolean;
  onSubmit: (
    reason: string,
    next: AdminLimitsResponse['velocity'],
  ) => Promise<boolean>;
}) {
  const [maxPayments, setMaxPayments] = useState(String(velocity.max_payments));
  const [windowSeconds, setWindowSeconds] = useState(String(velocity.window_seconds));
  const [blockMinutes, setBlockMinutes] = useState(String(velocity.block_minutes));
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setMaxPayments(String(velocity.max_payments));
      setWindowSeconds(String(velocity.window_seconds));
      setBlockMinutes(String(velocity.block_minutes));
      setReason('');
      setError(null);
    }
  }, [open, velocity]);

  const submit = () => {
    if (!reason.trim()) {
      setError('An audit reason is required.');
      return;
    }
    const errors = [
      positiveIntegerError(maxPayments, 'Max payments'),
      positiveIntegerError(windowSeconds, 'Window seconds'),
      positiveIntegerError(blockMinutes, 'Block minutes'),
    ].filter((value): value is string => Boolean(value));
    if (errors.length > 0) {
      setError(errors[0]);
      return;
    }
    setError(null);
    void onSubmit(reason.trim(), {
      max_payments: Number(maxPayments),
      window_seconds: Number(windowSeconds),
      block_minutes: Number(blockMinutes),
    }).then((ok) => {
      if (ok) onOpenChange(false);
    });
  };

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(next) => {
        if (!next && loading) return;
        onOpenChange(next);
      }}
      title="Edit fraud velocity rule"
      description="Block a payer temporarily when they exceed the payment count inside the sliding window."
      confirmLabel="Save velocity rule"
      onConfirm={submit}
      loading={loading}
    >
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1.5">
            <Label htmlFor="velocity-max">Max payments</Label>
            <Input
              id="velocity-max"
              type="number"
              min={1}
              value={maxPayments}
              onChange={(event) => setMaxPayments(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="velocity-window">Window (seconds)</Label>
            <Input
              id="velocity-window"
              type="number"
              min={1}
              value={windowSeconds}
              onChange={(event) => setWindowSeconds(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="velocity-block">Block (minutes)</Label>
            <Input
              id="velocity-block"
              type="number"
              min={1}
              value={blockMinutes}
              onChange={(event) => setBlockMinutes(event.target.value)}
            />
          </div>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="velocity-reason">Audit reason</Label>
          <Input
            id="velocity-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={200}
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

export function AdminLimitsPage() {
  useDocumentTitle('Limits & fraud · Admin');
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);
  const [editingDaily, setEditingDaily] = useState<'basic' | 'verified' | null>(null);
  const [editingSingle, setEditingSingle] = useState(false);
  const [editingVelocity, setEditingVelocity] = useState(false);

  const query = useQuery({
    queryKey: ['admin', 'limits'],
    queryFn: adminService.getLimits,
  });

  const run = async (action: () => Promise<AdminLimitsResponse>, message: string) => {
    setPending(true);
    try {
      const response = await action();
      queryClient.setQueryData(['admin', 'limits'], response);
      notify(message);
      await queryClient.invalidateQueries({ queryKey: ['admin', 'limits'] });
      return true;
    } catch (error) {
      notify(normalizeApiError(error).message, 'error');
      return false;
    } finally {
      setPending(false);
      setEditingDaily(null);
      setEditingSingle(false);
      setEditingVelocity(false);
    }
  };

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Limits & fraud configuration"
        description="Manage daily and single-payment limits plus the runtime velocity/fraud rule."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            <RefreshCw className={query.isFetching ? 'animate-spin' : undefined} />
            Refresh
          </Button>
        }
      />

      {query.isPending ? (
        <Card>
          <CardContent className="p-6">
            <TableSkeleton rows={4} columns={3} />
          </CardContent>
        </Card>
      ) : error ? (
        <LoadError
          title="Could not load limits configuration"
          message={error.message}
          onRetry={() => void query.refetch()}
        />
      ) : !data ? null : (
        <>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Wallet className="size-4 text-primary" aria-hidden="true" />
                  Daily payment limits
                </CardTitle>
                <CardDescription>
                  Cumulative bill payments per day. Timezone: {data.timezone}.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {(['basic', 'verified'] as const).map((level) => (
                  <div
                    key={level}
                    className="flex items-center justify-between gap-3 rounded-lg border border-border/70 p-3.5"
                  >
                    <div>
                      <p className="text-xs uppercase tracking-wide text-muted-foreground">
                        {level} accounts
                      </p>
                      <p className="mt-1 text-lg font-bold tabular-nums">
                        {data.limits.daily_payment_limit[level] ?? '—'} EGP
                      </p>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setEditingDaily(level)}
                    >
                      <Edit3 />
                      Edit
                    </Button>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Wallet className="size-4 text-primary" aria-hidden="true" />
                  Single-payment limits
                </CardTitle>
                <CardDescription>
                  Global minimum and maximum bill amount, excluding fees.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <dl className="grid grid-cols-2 gap-3">
                  <div className="rounded-lg border border-border/70 p-3.5">
                    <dt className="text-xs text-muted-foreground">Minimum</dt>
                    <dd className="mt-1 text-lg font-bold tabular-nums">
                      {data.limits.single_payment.min} EGP
                    </dd>
                  </div>
                  <div className="rounded-lg border border-border/70 p-3.5">
                    <dt className="text-xs text-muted-foreground">Maximum</dt>
                    <dd className="mt-1 text-lg font-bold tabular-nums">
                      {data.limits.single_payment.max} EGP
                    </dd>
                  </div>
                </dl>
                <Button
                  variant="outline"
                  size="sm"
                  className="mt-4"
                  onClick={() => setEditingSingle(true)}
                >
                  <Edit3 />
                  Edit single-payment limits
                </Button>
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1.5">
                  <CardTitle className="flex items-center gap-2">
                    <ShieldAlert className="size-4 text-primary" aria-hidden="true" />
                    Fraud & velocity rule
                  </CardTitle>
                  <CardDescription>
                    Temporarily blocks a payer who submits too many payments in a sliding window.
                  </CardDescription>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setEditingVelocity(true)}
                >
                  <Edit3 />
                  Edit velocity rule
                </Button>
              </div>
            </CardHeader>
            <CardContent>
              <dl className="grid gap-4 sm:grid-cols-3">
                <div className="rounded-lg border border-border/70 p-3.5">
                  <dt className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Timer className="size-3.5" aria-hidden="true" />
                    Max payments
                  </dt>
                  <dd className="mt-1 text-2xl font-bold tabular-nums">
                    {data.velocity.max_payments}
                  </dd>
                </div>
                <div className="rounded-lg border border-border/70 p-3.5">
                  <dt className="text-xs text-muted-foreground">Window (seconds)</dt>
                  <dd className="mt-1 text-2xl font-bold tabular-nums">
                    {data.velocity.window_seconds}
                  </dd>
                </div>
                <div className="rounded-lg border border-border/70 p-3.5">
                  <dt className="text-xs text-muted-foreground">Block duration (minutes)</dt>
                  <dd className="mt-1 text-2xl font-bold tabular-nums">
                    {data.velocity.block_minutes}
                  </dd>
                </div>
              </dl>
            </CardContent>
          </Card>
        </>
      )}

      <DailyLimitDialog
        open={editingDaily !== null}
        onOpenChange={(open) => {
          if (!open && !pending) setEditingDaily(null);
        }}
        level={editingDaily ?? 'basic'}
        currentAmount={
          editingDaily && data ? data.limits.daily_payment_limit[editingDaily] ?? '' : ''
        }
        loading={pending}
        onSubmit={(reason, amount) => {
          if (!editingDaily) return Promise.resolve(false);
          return run(
            () => adminService.updateDailyLimit(editingDaily, reason, amount),
            'Daily payment limit updated.',
          );
        }}
      />

      <SinglePaymentDialog
        open={editingSingle}
        onOpenChange={(open) => {
          if (!open && !pending) setEditingSingle(false);
        }}
        min={data?.limits.single_payment.min ?? ''}
        max={data?.limits.single_payment.max ?? ''}
        loading={pending}
        onSubmit={(reason, min, max) =>
          run(
            () => adminService.updateSinglePaymentLimits(reason, min, max),
            'Single-payment limits updated.',
          )
        }
      />

      <VelocityDialog
        open={editingVelocity}
        onOpenChange={(open) => {
          if (!open && !pending) setEditingVelocity(false);
        }}
        velocity={data?.velocity ?? { max_payments: 1, window_seconds: 1, block_minutes: 1 }}
        loading={pending}
        onSubmit={(reason, velocity) =>
          run(
            () => adminService.updateVelocity(reason, velocity),
            'Fraud velocity rule updated.',
          )
        }
      />
    </div>
  );
}

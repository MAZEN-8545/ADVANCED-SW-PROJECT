import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Edit3, Percent, Plus, RefreshCw, Tag } from 'lucide-react';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { useAdminToast } from '@/features/admin/AdminToastProvider';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { adminService } from '@/services/admin';
import type { FeePromotion, FeeRule, FeesRules } from '@/types/api';

const DECIMAL_PATTERN = /^(?:0|[1-9]\d*)(?:\.\d+)?$/;

function decimalError(value: string, label: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return `${label} is required.`;
  if (!DECIMAL_PATTERN.test(trimmed)) {
    return `${label} must be a non-negative decimal string.`;
  }
  return null;
}

function formatFeeRule(rule: FeeRule): string {
  if (rule.type === 'fixed') return `Fixed fee: ${rule.amount} EGP`;
  if (rule.type === 'percentage') {
    return `Percentage: rate ${rule.rate}, minimum ${rule.minimum} EGP (${rule.rounding})`;
  }
  return `Tiered: ${rule.tiers
    .map((tier) =>
      tier.up_to
        ? `up to ${tier.up_to} → ${tier.fee} EGP`
        : `above ${tier.above ?? '—'} → ${tier.fee} EGP`,
    )
    .join('; ')}`;
}

interface TierDraft {
  up_to: string;
  above: string;
  fee: string;
}

function FeeRuleDialog({
  open,
  onOpenChange,
  feeKey,
  rule,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  feeKey?: string;
  rule?: FeeRule;
  loading: boolean;
  onSubmit: (key: string, reason: string, nextRule: FeeRule) => Promise<boolean>;
}) {
  const [key, setKey] = useState('');
  const [type, setType] = useState<FeeRule['type']>('fixed');
  const [amount, setAmount] = useState('');
  const [rate, setRate] = useState('');
  const [minimum, setMinimum] = useState('0.00');
  const [tiers, setTiers] = useState<TierDraft[]>([{ up_to: '', above: '', fee: '' }]);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setKey(feeKey ?? '');
    setType(rule?.type ?? 'fixed');
    setAmount(rule?.type === 'fixed' ? rule.amount : '');
    setRate(rule?.type === 'percentage' ? rule.rate : '');
    setMinimum(rule?.type === 'percentage' ? rule.minimum : '0.00');
    setTiers(
      rule?.type === 'tiered' && rule.tiers.length > 0
        ? rule.tiers.map((tier) => ({
            up_to: tier.up_to ?? '',
            above: tier.above ?? '',
            fee: tier.fee,
          }))
        : [{ up_to: '', above: '', fee: '' }],
    );
    setReason('');
    setError(null);
  }, [open, feeKey, rule]);

  const updateTier = (index: number, field: keyof TierDraft, value: string) => {
    setTiers((current) =>
      current.map((tier, tierIndex) =>
        tierIndex === index ? { ...tier, [field]: value } : tier,
      ),
    );
  };

  const submit = () => {
    const trimmedKey = key.trim();
    if (!trimmedKey) {
      setError('Fee key is required.');
      return;
    }
    if (!reason.trim()) {
      setError('An audit reason is required.');
      return;
    }
    let nextRule: FeeRule;
    if (type === 'fixed') {
      const amountError = decimalError(amount, 'Fixed amount');
      if (amountError) {
        setError(amountError);
        return;
      }
      nextRule = { type: 'fixed', amount: amount.trim() };
    } else if (type === 'percentage') {
      const rateError = decimalError(rate, 'Rate');
      const minError = decimalError(minimum, 'Minimum');
      if (rateError || minError) {
        setError(rateError ?? minError);
        return;
      }
      nextRule = {
        type: 'percentage',
        rate: rate.trim(),
        minimum: minimum.trim(),
        rounding: 'ROUND_HALF_UP',
      };
    } else {
      if (tiers.length === 0) {
        setError('Add at least one tier.');
        return;
      }
      const parsedTiers: { up_to?: string | null; above?: string | null; fee: string }[] = [];
      for (let index = 0; index < tiers.length; index += 1) {
        const tier = tiers[index];
        const upTo = tier.up_to.trim();
        const above = tier.above.trim();
        const fee = tier.fee.trim();
        if (!upTo && !above) {
          setError(`Tier ${index + 1} needs an "up to" or "above" boundary.`);
          return;
        }
        if (upTo && above) {
          setError(`Tier ${index + 1} cannot set both "up to" and "above".`);
          return;
        }
        const boundError = decimalError(upTo || above, `Tier ${index + 1} boundary`);
        const feeError = decimalError(fee, `Tier ${index + 1} fee`);
        if (boundError || feeError) {
          setError(boundError ?? feeError);
          return;
        }
        parsedTiers.push({
          up_to: upTo || null,
          above: above || null,
          fee,
        });
      }
      nextRule = { type: 'tiered', tiers: parsedTiers };
    }
    setError(null);
    void onSubmit(trimmedKey, reason.trim(), nextRule).then((ok) => {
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
      title={feeKey ? `Edit fee rule: ${feeKey}` : 'Add fee rule'}
      description="Fee keys match a service public ID or biller code. Changes are audited with your reason."
      confirmLabel="Save fee rule"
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
          <Label htmlFor="fee-key">Fee key</Label>
          <Input
            id="fee-key"
            value={key}
            onChange={(event) => setKey(event.target.value)}
            disabled={Boolean(feeKey)}
            placeholder="e.g. electricity or mobile_topup"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="fee-type">Rule type</Label>
          <Select value={type} onValueChange={(value) => setType(value as FeeRule['type'])}>
            <SelectTrigger id="fee-type">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="fixed">Fixed fee</SelectItem>
              <SelectItem value="percentage">Percentage fee</SelectItem>
              <SelectItem value="tiered">Tiered fee</SelectItem>
            </SelectContent>
          </Select>
        </div>

        {type === 'fixed' ? (
          <div className="space-y-1.5">
            <Label htmlFor="fee-amount">Fixed amount (EGP)</Label>
            <Input
              id="fee-amount"
              inputMode="decimal"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
            />
          </div>
        ) : null}

        {type === 'percentage' ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="fee-rate">Rate</Label>
              <Input
                id="fee-rate"
                inputMode="decimal"
                value={rate}
                onChange={(event) => setRate(event.target.value)}
                placeholder="e.g. 0.015"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="fee-minimum">Minimum fee (EGP)</Label>
              <Input
                id="fee-minimum"
                inputMode="decimal"
                value={minimum}
                onChange={(event) => setMinimum(event.target.value)}
              />
            </div>
            <p className="text-xs text-muted-foreground sm:col-span-2">
              Rounding is fixed to ROUND_HALF_UP.
            </p>
          </div>
        ) : null}

        {type === 'tiered' ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label>Tiers</Label>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() =>
                  setTiers((current) => [...current, { up_to: '', above: '', fee: '' }])
                }
              >
                <Plus />
                Add tier
              </Button>
            </div>
            {tiers.map((tier, index) => (
              <div key={index} className="grid gap-2 rounded-lg border border-border/70 p-2.5 sm:grid-cols-4">
                <div>
                  <Label htmlFor={`tier-up-to-${index}`} className="text-xs">
                    Up to
                  </Label>
                  <Input
                    id={`tier-up-to-${index}`}
                    className="mt-1"
                    inputMode="decimal"
                    value={tier.up_to}
                    onChange={(event) => updateTier(index, 'up_to', event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={`tier-above-${index}`} className="text-xs">
                    Above
                  </Label>
                  <Input
                    id={`tier-above-${index}`}
                    className="mt-1"
                    inputMode="decimal"
                    value={tier.above}
                    onChange={(event) => updateTier(index, 'above', event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={`tier-fee-${index}`} className="text-xs">
                    Fee (EGP)
                  </Label>
                  <Input
                    id={`tier-fee-${index}`}
                    className="mt-1"
                    inputMode="decimal"
                    value={tier.fee}
                    onChange={(event) => updateTier(index, 'fee', event.target.value)}
                  />
                </div>
                <div className="flex items-end">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={tiers.length <= 1}
                    onClick={() =>
                      setTiers((current) => current.filter((_, tierIndex) => tierIndex !== index))
                    }
                  >
                    Remove
                  </Button>
                </div>
              </div>
            ))}
          </div>
        ) : null}

        <div className="space-y-1.5">
          <Label htmlFor="fee-reason">Audit reason</Label>
          <Input
            id="fee-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={200}
            placeholder="Why is this configuration changing?"
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

function CommissionDialog({
  open,
  onOpenChange,
  currentShare,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  currentShare: string;
  loading: boolean;
  onSubmit: (reason: string, share: string) => Promise<boolean>;
}) {
  const [share, setShare] = useState(currentShare);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setShare(currentShare);
      setReason('');
      setError(null);
    }
  }, [open, currentShare]);

  const submit = () => {
    if (!reason.trim()) {
      setError('An audit reason is required.');
      return;
    }
    const shareError = decimalError(share, 'Agent share of fee');
    if (shareError) {
      setError(shareError);
      return;
    }
    setError(null);
    void onSubmit(reason.trim(), share.trim()).then((ok) => {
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
      title="Edit agent commission"
      description="Set the fraction of each charged fee credited to the collecting agent."
      confirmLabel="Save commission"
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
          <Label htmlFor="commission-share">Agent share of fee</Label>
          <Input
            id="commission-share"
            inputMode="decimal"
            value={share}
            onChange={(event) => setShare(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="commission-reason">Audit reason</Label>
          <Input
            id="commission-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={200}
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

function PromotionDialog({
  open,
  onOpenChange,
  promotion,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  promotion: FeePromotion;
  loading: boolean;
  onSubmit: (reason: string, promotion: FeePromotion | null) => Promise<boolean>;
}) {
  const [biller, setBiller] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setBiller(promotion.biller ?? '');
      setStartDate(promotion.start_date ?? '');
      setEndDate(promotion.end_date ?? '');
      setReason('');
      setError(null);
    }
  }, [open, promotion]);

  const submit = () => {
    if (!reason.trim()) {
      setError('An audit reason is required.');
      return;
    }
    if (startDate && endDate && startDate > endDate) {
      setError('Promotion end date cannot be before the start date.');
      return;
    }
    const trimmedBiller = biller.trim();
    const next: FeePromotion | null = trimmedBiller
      ? {
          biller: trimmedBiller,
          start_date: startDate || null,
          end_date: endDate || null,
        }
      : null;
    setError(null);
    void onSubmit(reason.trim(), next).then((ok) => {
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
      title="Edit promotion window"
      description="Configure one biller promotion with inclusive start and end dates. Leave biller empty to clear the promotion."
      confirmLabel="Save promotion"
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
          <Label htmlFor="promotion-biller">Promotion biller (optional)</Label>
          <Input
            id="promotion-biller"
            value={biller}
            onChange={(event) => setBiller(event.target.value)}
            placeholder="Biller code, e.g. electroco"
          />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="promotion-start">Start date</Label>
            <Input
              id="promotion-start"
              type="date"
              value={startDate}
              onChange={(event) => setStartDate(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="promotion-end">End date</Label>
            <Input
              id="promotion-end"
              type="date"
              value={endDate}
              onChange={(event) => setEndDate(event.target.value)}
            />
          </div>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="promotion-reason">Audit reason</Label>
          <Input
            id="promotion-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={200}
          />
        </div>
      </div>
    </ConfirmDialog>
  );
}

export function AdminFeesPage() {
  useDocumentTitle('Fees & commission · Admin');
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);
  const [editingRule, setEditingRule] = useState<{ key?: string; rule?: FeeRule } | null>(null);
  const [editingCommission, setEditingCommission] = useState(false);
  const [editingPromotion, setEditingPromotion] = useState(false);

  const query = useQuery({
    queryKey: ['admin', 'fees'],
    queryFn: adminService.getFees,
  });

  const applyRules = (rules: FeesRules) => {
    queryClient.setQueryData(['admin', 'fees'], rules);
  };

  const run = async (action: () => Promise<FeesRules>, message: string): Promise<boolean> => {
    setPending(true);
    try {
      const rules = await action();
      applyRules(rules);
      notify(message);
      await queryClient.invalidateQueries({ queryKey: ['admin', 'fees'] });
      return true;
    } catch (error) {
      notify(normalizeApiError(error).message, 'error');
      return false;
    } finally {
      setPending(false);
      setEditingRule(null);
      setEditingCommission(false);
      setEditingPromotion(false);
    }
  };

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Fees & commission"
        description="Configure bill payment fees, promotion windows and agent commission with audited reasons."
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
            >
              <RefreshCw className={query.isFetching ? 'animate-spin' : undefined} />
              Refresh
            </Button>
            <Button size="sm" onClick={() => setEditingRule({})}>
              <Plus />
              Add rule
            </Button>
          </>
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
          title="Could not load fee configuration"
          message={error.message}
          onRetry={() => void query.refetch()}
        />
      ) : !data ? null : (
        <>
          <Card>
            <CardHeader>
              <CardTitle>Fee rules</CardTitle>
              <CardDescription>
                Monetary values are stored as decimal strings and validated by the backend.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {Object.keys(data.fees).length === 0 ? (
                <EmptyState
                  icon={Percent}
                  title="No fee rules configured"
                  description="Add at least one fee rule for bill payments."
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-border/70 text-xs uppercase tracking-wide text-muted-foreground">
                        <th className="pb-3 pe-4 text-start font-semibold">Key</th>
                        <th className="pb-3 pe-4 text-start font-semibold">Type</th>
                        <th className="pb-3 pe-4 text-start font-semibold">Configuration</th>
                        <th className="pb-3 text-end font-semibold">
                          <span className="sr-only">Actions</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/60">
                      {Object.entries(data.fees).map(([key, rule]) => (
                        <tr key={key}>
                          <td className="py-3.5 pe-4 font-mono text-xs font-semibold">{key}</td>
                          <td className="py-3.5 pe-4">
                            <Badge variant="info">{rule.type}</Badge>
                          </td>
                          <td className="py-3.5 pe-4 text-xs leading-relaxed">
                            {formatFeeRule(rule)}
                          </td>
                          <td className="py-3.5 text-end">
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => setEditingRule({ key, rule })}
                            >
                              <Edit3 />
                              Edit
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </CardContent>
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <CardTitle className="flex items-center gap-2">
                      <Percent className="size-4 text-primary" aria-hidden="true" />
                      Agent commission
                    </CardTitle>
                    <CardDescription>Share of each charged fee credited to the agent.</CardDescription>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setEditingCommission(true)}
                  >
                    <Edit3 />
                    Edit
                  </Button>
                </div>
              </CardHeader>
              <CardContent>
                <p className="text-2xl font-bold tabular-nums">
                  {data.commission.agent_share_of_fee}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  Fraction of the charged fee (e.g. 0.40 = 40%).
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <CardTitle className="flex items-center gap-2">
                      <Tag className="size-4 text-primary" aria-hidden="true" />
                      Biller promotion
                    </CardTitle>
                    <CardDescription>One active biller promotion window (inclusive dates).</CardDescription>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setEditingPromotion(true)}
                  >
                    <Edit3 />
                    Edit
                  </Button>
                </div>
              </CardHeader>
              <CardContent>
                {data.promotion.biller ? (
                  <dl className="grid gap-3 text-sm sm:grid-cols-3">
                    <div>
                      <dt className="text-xs text-muted-foreground">Biller</dt>
                      <dd className="mt-0.5 font-semibold">{data.promotion.biller}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted-foreground">Start date</dt>
                      <dd className="mt-0.5">{data.promotion.start_date ?? '—'}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted-foreground">End date</dt>
                      <dd className="mt-0.5">{data.promotion.end_date ?? '—'}</dd>
                    </div>
                  </dl>
                ) : (
                  <p className="text-sm text-muted-foreground">No promotion configured.</p>
                )}
              </CardContent>
            </Card>
          </div>
        </>
      )}

      <FeeRuleDialog
        open={Boolean(editingRule)}
        onOpenChange={(open) => {
          if (!open && !pending) setEditingRule(null);
        }}
        feeKey={editingRule?.key}
        rule={editingRule?.rule}
        loading={pending}
        onSubmit={(key, reason, rule) =>
          run(() => adminService.updateFeeRule(key, reason, rule), 'Fee rule saved.')
        }
      />

      <CommissionDialog
        open={editingCommission}
        onOpenChange={(open) => {
          if (!open && !pending) setEditingCommission(false);
        }}
        currentShare={data?.commission.agent_share_of_fee ?? '0.00'}
        loading={pending}
        onSubmit={(reason, share) =>
          run(() => adminService.updateCommission(reason, share), 'Commission updated.')
        }
      />

      <PromotionDialog
        open={editingPromotion}
        onOpenChange={(open) => {
          if (!open && !pending) setEditingPromotion(false);
        }}
        promotion={data?.promotion ?? { biller: null, start_date: null, end_date: null }}
        loading={pending}
        onSubmit={(reason, promotion) =>
          run(() => adminService.updatePromotion(reason, promotion), 'Promotion updated.')
        }
      />
    </div>
  );
}

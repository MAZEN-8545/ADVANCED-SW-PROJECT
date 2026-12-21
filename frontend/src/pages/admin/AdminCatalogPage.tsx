import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  BookOpen,
  Edit3,
  Plus,
  RefreshCw,
  Trash2,
  ToggleLeft,
  ToggleRight,
} from 'lucide-react';
import { ActiveBadge } from '@/components/admin/AdminBadges';
import { EmptyState, LoadError, TableSkeleton } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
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
import { getCategoryMeta } from '@/features/billers/catalogMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { adminService } from '@/services/admin';
import type {
  AdminCatalogBiller,
  AdminCatalogField,
  AdminCatalogService,
  BillerCategory,
  FeeRule,
} from '@/types/api';

const CATEGORIES: BillerCategory[] = ['ELECTRICITY', 'WATER', 'MOBILE', 'INTERNET'];
const INTEGRATION_STYLES = [
  { value: 'NONE', label: 'Not configured' },
  { value: 'REST_SYNC', label: 'REST sync' },
  { value: 'SOAP_XML', label: 'SOAP XML' },
  { value: 'REST_ASYNC_CALLBACK', label: 'REST async callback' },
  { value: 'BATCH_FILE', label: 'Batch file' },
] as const;

type IntegrationStyle = AdminCatalogBiller['integration_style'];

function nullableIntegration(value: string): IntegrationStyle {
  return value === 'NONE' ? null : (value as Exclude<IntegrationStyle, null>);
}

function identifierFieldLabel(identifierField: string): string {
  const words = identifierField
    .replace(/[_-]+/g, ' ')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .trim();
  if (!words) return identifierField;
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function decimalInputError(value: string, label: string): string | null {
  const trimmed = value.trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(trimmed)) {
    return `${label} must be a positive decimal string with up to 2 decimal places.`;
  }
  return null;
}

const FEE_DECIMAL_PATTERN = /^(?:0|[1-9]\d*)(?:\.\d+)?$/;

function feeDecimalError(value: string, label: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return `${label} is required.`;
  if (!FEE_DECIMAL_PATTERN.test(trimmed)) {
    return `${label} must be a non-negative decimal string.`;
  }
  return null;
}

interface TierDraft {
  up_to: string;
  above: string;
  fee: string;
}

function CatalogFeeRuleDialog({
  open,
  onOpenChange,
  feeKey,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  feeKey?: string;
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
    setType('fixed');
    setAmount('');
    setRate('');
    setMinimum('0.00');
    setTiers([{ up_to: '', above: '', fee: '' }]);
    setReason('');
    setError(null);
  }, [open, feeKey]);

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
      const amountError = feeDecimalError(amount, 'Fixed amount');
      if (amountError) {
        setError(amountError);
        return;
      }
      nextRule = { type: 'fixed', amount: amount.trim() };
    } else if (type === 'percentage') {
      const rateError = feeDecimalError(rate, 'Rate');
      const minError = feeDecimalError(minimum, 'Minimum');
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
        const boundError = feeDecimalError(upTo || above, `Tier ${index + 1} boundary`);
        const feeError = feeDecimalError(fee, `Tier ${index + 1} fee`);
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
      title={feeKey ? `Configure fee rule: ${feeKey}` : 'Add fee rule'}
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
          <Label htmlFor="catalog-fee-key">Fee key</Label>
          <Input
            id="catalog-fee-key"
            value={key}
            onChange={(event) => setKey(event.target.value)}
            disabled={Boolean(feeKey)}
            placeholder="e.g. electricity or mobile_topup"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="catalog-fee-type">Rule type</Label>
          <Select value={type} onValueChange={(value) => setType(value as FeeRule['type'])}>
            <SelectTrigger id="catalog-fee-type">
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
            <Label htmlFor="catalog-fee-amount">Fixed amount (EGP)</Label>
            <Input
              id="catalog-fee-amount"
              inputMode="decimal"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
            />
          </div>
        ) : null}
        {type === 'percentage' ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="catalog-fee-rate">Rate</Label>
              <Input
                id="catalog-fee-rate"
                inputMode="decimal"
                value={rate}
                onChange={(event) => setRate(event.target.value)}
                placeholder="e.g. 0.015"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="catalog-fee-minimum">Minimum fee (EGP)</Label>
              <Input
                id="catalog-fee-minimum"
                inputMode="decimal"
                value={minimum}
                onChange={(event) => setMinimum(event.target.value)}
              />
            </div>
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
              <div
                key={index}
                className="grid gap-2 rounded-lg border border-border/70 p-2.5 sm:grid-cols-4"
              >
                <div>
                  <Label htmlFor={`catalog-tier-up-to-${index}`} className="text-xs">
                    Up to
                  </Label>
                  <Input
                    id={`catalog-tier-up-to-${index}`}
                    className="mt-1"
                    inputMode="decimal"
                    value={tier.up_to}
                    onChange={(event) => updateTier(index, 'up_to', event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={`catalog-tier-above-${index}`} className="text-xs">
                    Above
                  </Label>
                  <Input
                    id={`catalog-tier-above-${index}`}
                    className="mt-1"
                    inputMode="decimal"
                    value={tier.above}
                    onChange={(event) => updateTier(index, 'above', event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={`catalog-tier-fee-${index}`} className="text-xs">
                    Fee (EGP)
                  </Label>
                  <Input
                    id={`catalog-tier-fee-${index}`}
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
          <Label htmlFor="catalog-fee-reason">Audit reason</Label>
          <Input
            id="catalog-fee-reason"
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

function BillerFormDialog({
  open,
  onOpenChange,
  biller,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  biller?: AdminCatalogBiller;
  loading: boolean;
  onSubmit: (payload: {
    code: string;
    name: string;
    category: string;
    integration_style: string | null;
  }) => Promise<boolean>;
}) {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [category, setCategory] = useState<BillerCategory>('ELECTRICITY');
  const [integrationStyle, setIntegrationStyle] = useState<string>('NONE');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setCode(biller?.code ?? '');
      setName(biller?.name ?? '');
      setCategory(biller?.category ?? 'ELECTRICITY');
      setIntegrationStyle(biller?.integration_style ?? 'NONE');
      setError(null);
    }
  }, [open, biller]);

  const submit = () => {
    const trimmedCode = code.trim();
    const trimmedName = name.trim();
    if (!biller && !/^[a-z0-9][a-z0-9_-]{0,31}$/.test(trimmedCode)) {
      setError('Biller code must be lowercase letters, digits, "_" or "-" (max 32 characters).');
      return;
    }
    if (!trimmedName) {
      setError('Biller name is required.');
      return;
    }
    setError(null);
    void onSubmit({
      code: trimmedCode,
      name: trimmedName,
      category,
      integration_style: nullableIntegration(integrationStyle),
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
      title={biller ? `Edit ${biller.name}` : 'Add biller'}
      description={
        biller
          ? 'Update biller metadata. Code changes are not supported after creation.'
          : 'Create a biller in the shared catalog. It is active by default.'
      }
      confirmLabel={biller ? 'Save biller' : 'Add biller'}
      onConfirm={submit}
      loading={loading}
    >
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="space-y-3">
        {!biller ? (
          <div className="space-y-1.5">
            <Label htmlFor="biller-code">Biller code</Label>
            <Input
              id="biller-code"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              placeholder="e.g. electroco"
            />
          </div>
        ) : null}
        <div className="space-y-1.5">
          <Label htmlFor="biller-name">Name</Label>
          <Input
            id="biller-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="biller-category">Category</Label>
          <Select value={category} onValueChange={(value) => setCategory(value as BillerCategory)}>
            <SelectTrigger id="biller-category">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {CATEGORIES.map((option) => (
                <SelectItem key={option} value={option}>
                  {getCategoryMeta(option).label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="biller-integration">Integration style</Label>
          <Select value={integrationStyle} onValueChange={setIntegrationStyle}>
            <SelectTrigger id="biller-integration">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {INTEGRATION_STYLES.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
    </ConfirmDialog>
  );
}

function ServiceFormDialog({
  open,
  onOpenChange,
  billerCode,
  service,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  billerCode?: string;
  service?: AdminCatalogService;
  loading: boolean;
  onSubmit: (payload: {
    public_id: string;
    name: string;
    identifier_field: string;
    min_amount: string;
    max_amount: string;
    customer_sets_amount: boolean;
  }) => Promise<boolean>;
}) {
  const [publicId, setPublicId] = useState('');
  const [name, setName] = useState('');
  const [identifierField, setIdentifierField] = useState('');
  const [minAmount, setMinAmount] = useState('0.00');
  const [maxAmount, setMaxAmount] = useState('0.00');
  const [customerSetsAmount, setCustomerSetsAmount] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setPublicId(service?.public_id ?? '');
      setName(service?.name ?? '');
      setIdentifierField(service?.identifier_field ?? '');
      setMinAmount(service?.min_amount ?? '0.00');
      setMaxAmount(service?.max_amount ?? '0.00');
      setCustomerSetsAmount(service?.customer_sets_amount ?? false);
      setError(null);
    }
  }, [open, service]);

  const submit = () => {
    const id = publicId.trim();
    if (!service && !id) {
      setError('Service public ID is required.');
      return;
    }
    if (!name.trim()) {
      setError('Service name is required.');
      return;
    }
    if (!identifierField.trim()) {
      setError('Identifier field is required.');
      return;
    }
    const minError = decimalInputError(minAmount, 'Minimum amount');
    const maxError = decimalInputError(maxAmount, 'Maximum amount');
    if (minError || maxError) {
      setError(minError ?? maxError);
      return;
    }
    if (Number(minAmount) > Number(maxAmount)) {
      setError('Minimum amount cannot exceed maximum amount.');
      return;
    }
    setError(null);
    void onSubmit({
      public_id: id,
      name: name.trim(),
      identifier_field: identifierField.trim(),
      min_amount: minAmount.trim(),
      max_amount: maxAmount.trim(),
      customer_sets_amount: customerSetsAmount,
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
      title={service ? `Edit ${service.name}` : `Add service${billerCode ? ` to ${billerCode}` : ''}`}
      description="Services define the identifier field and bill amount boundaries for a biller. A required input field for the identifier is created automatically."
      confirmLabel={service ? 'Save service' : 'Add service'}
      onConfirm={submit}
      loading={loading}
    >
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        {!service ? (
          <div className="space-y-1.5 sm:col-span-2">
            <Label htmlFor="service-public-id">Service public ID</Label>
            <Input
              id="service-public-id"
              value={publicId}
              onChange={(event) => setPublicId(event.target.value)}
              placeholder="e.g. electricity"
            />
          </div>
        ) : null}
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="service-name">Name</Label>
          <Input
            id="service-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
          />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="service-identifier">Identifier field</Label>
          <Input
            id="service-identifier"
            value={identifierField}
            onChange={(event) => setIdentifierField(event.target.value)}
            placeholder="e.g. meter_number"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="service-min">Minimum amount</Label>
          <Input
            id="service-min"
            value={minAmount}
            onChange={(event) => setMinAmount(event.target.value)}
            inputMode="decimal"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="service-max">Maximum amount</Label>
          <Input
            id="service-max"
            value={maxAmount}
            onChange={(event) => setMaxAmount(event.target.value)}
            inputMode="decimal"
          />
        </div>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id="service-customer-amount"
            type="checkbox"
            className="size-4 rounded border-input"
            checked={customerSetsAmount}
            onChange={(event) => setCustomerSetsAmount(event.target.checked)}
          />
          Customer supplies the bill amount
        </label>
      </div>
    </ConfirmDialog>
  );
}

function FieldFormDialog({
  open,
  onOpenChange,
  field,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  field?: AdminCatalogField;
  loading: boolean;
  onSubmit: (payload: {
    name: string;
    label: string;
    display_order: number;
    is_required: boolean;
    validation_pattern: string | null;
  }) => Promise<boolean>;
}) {
  const [name, setName] = useState('');
  const [label, setLabel] = useState('');
  const [displayOrder, setDisplayOrder] = useState('0');
  const [isRequired, setIsRequired] = useState(true);
  const [pattern, setPattern] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setName(field?.name ?? '');
      setLabel(field?.label ?? '');
      setDisplayOrder(String(field?.display_order ?? 0));
      setIsRequired(field?.is_required ?? true);
      setPattern(field?.validation_pattern ?? '');
      setError(null);
    }
  }, [open, field]);

  const submit = () => {
    if (!name.trim()) {
      setError('Field name is required.');
      return;
    }
    if (!label.trim()) {
      setError('Field label is required.');
      return;
    }
    const order = Number(displayOrder);
    if (!Number.isInteger(order) || order < 0) {
      setError('Display order must be a non-negative whole number.');
      return;
    }
    setError(null);
    void onSubmit({
      name: name.trim(),
      label: label.trim(),
      display_order: order,
      is_required: isRequired,
      validation_pattern: pattern.trim() || null,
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
      title={field ? `Edit field ${field.name}` : 'Add input field'}
      description="Input fields drive the customer payment form and server-side validation metadata."
      confirmLabel={field ? 'Save field' : 'Add field'}
      onConfirm={submit}
      loading={loading}
    >
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="field-name">Name</Label>
          <Input
            id="field-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={64}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="field-label">Label</Label>
          <Input
            id="field-label"
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            maxLength={120}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="field-order">Display order</Label>
          <Input
            id="field-order"
            type="number"
            min={0}
            value={displayOrder}
            onChange={(event) => setDisplayOrder(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="field-pattern">Validation pattern (optional)</Label>
          <Input
            id="field-pattern"
            value={pattern}
            onChange={(event) => setPattern(event.target.value)}
            maxLength={255}
          />
        </div>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id="field-required"
            type="checkbox"
            className="size-4 rounded border-input"
            checked={isRequired}
            onChange={(event) => setIsRequired(event.target.checked)}
          />
          Required field
        </label>
      </div>
    </ConfirmDialog>
  );
}

type ModalState =
  | { type: 'create-biller' }
  | { type: 'edit-biller'; biller: AdminCatalogBiller }
  | { type: 'toggle-biller'; biller: AdminCatalogBiller }
  | { type: 'create-service'; billerCode: string }
  | { type: 'edit-service'; service: AdminCatalogService }
  | { type: 'toggle-service'; service: AdminCatalogService }
  | { type: 'create-field'; publicId: string }
  | { type: 'edit-field'; publicId: string; field: AdminCatalogField }
  | { type: 'delete-field'; publicId: string; field: AdminCatalogField }
  | { type: 'configure-fee'; service: AdminCatalogService }
  | null;

export function AdminCatalogPage() {
  useDocumentTitle('Biller catalog · Admin');
  const { notify } = useAdminToast();
  const queryClient = useQueryClient();
  const [modal, setModal] = useState<ModalState>(null);
  const [pending, setPending] = useState(false);

  const query = useQuery({
    queryKey: ['admin', 'catalog'],
    queryFn: adminService.getCatalog,
  });

  const run = async (
    action: () => Promise<unknown>,
    successMessage: string,
  ): Promise<boolean> => {
    setPending(true);
    try {
      await action();
      notify(successMessage);
      return true;
    } catch (error) {
      notify(normalizeApiError(error).message, 'error');
      return false;
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['admin', 'catalog'] });
      setPending(false);
      setModal(null);
    }
  };

  const data = query.data;
  const error = query.isError ? normalizeApiError(query.error) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Biller catalog"
        description="Manage billers, services and customer input fields. Inactive entries stay hidden from customers."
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
            <Button size="sm" onClick={() => setModal({ type: 'create-biller' })}>
              <Plus />
              Add biller
            </Button>
          </>
        }
      />

      {query.isPending ? (
        <Card>
          <CardContent className="p-6">
            <TableSkeleton rows={5} columns={4} />
          </CardContent>
        </Card>
      ) : error ? (
        <LoadError
          title="Could not load catalog"
          message={error.message}
          onRetry={() => void query.refetch()}
        />
      ) : !data || data.billers.length === 0 ? (
        <EmptyState
          icon={BookOpen}
          title="No billers configured"
          description="Add a biller to start building the payment catalog."
          action={
            <Button size="sm" onClick={() => setModal({ type: 'create-biller' })}>
              <Plus />
              Add biller
            </Button>
          }
        />
      ) : (
        <div className="space-y-5">
          {data.billers.map((biller) => {
            const category = getCategoryMeta(biller.category);
            return (
              <Card key={biller.code}>
                <CardHeader className="gap-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <CardTitle>{biller.name}</CardTitle>
                        <Badge variant="neutral" className="font-mono">
                          {biller.code}
                        </Badge>
                        <Badge variant="outline">{category.label}</Badge>
                        <ActiveBadge active={biller.active} />
                        {biller.adapter_supported === false ? (
                          <Badge variant="warning">Not payable</Badge>
                        ) : null}
                      </div>
                      <CardDescription>
                        Integration style: {biller.integration_style ?? 'Not configured'} ·{' '}
                        {biller.services.length} service
                        {biller.services.length === 1 ? '' : 's'}
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setModal({ type: 'edit-biller', biller })}
                      >
                        <Edit3 />
                        Edit
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setModal({ type: 'toggle-biller', biller })}
                      >
                        {biller.active ? <ToggleLeft /> : <ToggleRight />}
                        {biller.active ? 'Deactivate' : 'Activate'}
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => setModal({ type: 'create-service', billerCode: biller.code })}
                      >
                        <Plus />
                        Add service
                      </Button>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-4">
                  {biller.adapter_supported === false ? (
                    <Alert variant="warning">
                      <AlertTriangle />
                      <AlertTitle>Integration work required</AlertTitle>
                      <AlertDescription>
                        No biller adapter is implemented for code {biller.code}. Customers
                        cannot pay this biller&apos;s services until a payment integration
                        adapter, configuration and tests are added.
                      </AlertDescription>
                    </Alert>
                  ) : null}
                  {biller.services.length === 0 ? (
                    <p className="rounded-lg border border-dashed border-border bg-muted/30 px-4 py-5 text-center text-sm text-muted-foreground">
                      No services configured for this biller.
                    </p>
                  ) : (
                    biller.services.map((service) => (
                      <div
                        key={service.public_id}
                        className="rounded-xl border border-border/70 bg-muted/10 p-4"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <p className="font-semibold">{service.name}</p>
                              <Badge variant="neutral" className="font-mono">
                                {service.public_id}
                              </Badge>
                              <ActiveBadge active={service.active} />
                              {service.customer_sets_amount ? (
                                <Badge variant="info">Customer sets amount</Badge>
                              ) : null}
                              {service.fee_rule_configured === false ? (
                                <Badge variant="warning">Fee rule missing</Badge>
                              ) : null}
                            </div>
                            <p className="text-xs text-muted-foreground">
                              Identifier: <span className="font-mono">{service.identifier_field}</span>{' '}
                              · Amount {service.min_amount}–{service.max_amount} EGP
                            </p>
                          </div>
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => setModal({ type: 'edit-service', service })}
                            >
                              <Edit3 />
                              Edit
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => setModal({ type: 'toggle-service', service })}
                            >
                              {service.active ? <ToggleLeft /> : <ToggleRight />}
                              {service.active ? 'Deactivate' : 'Activate'}
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() =>
                                setModal({ type: 'create-field', publicId: service.public_id })
                              }
                            >
                              <Plus />
                              Add field
                            </Button>
                          </div>
                        </div>

                        {service.fee_rule_configured === false ? (
                          <Alert variant="warning" className="mt-4">
                            <AlertTriangle />
                            <AlertTitle>Payment fee not configured</AlertTitle>
                            <AlertDescription>
                              No fee rule is configured for this service. Customers cannot
                              complete a payment until an administrator configures one.
                              <div className="mt-3">
                                <Button
                                  size="sm"
                                  onClick={() =>
                                    setModal({ type: 'configure-fee', service })
                                  }
                                >
                                  Configure fee rule
                                </Button>
                              </div>
                            </AlertDescription>
                          </Alert>
                        ) : null}

                        <div className="mt-4">
                          {service.input_fields.length === 0 ? (
                            <p className="text-xs text-muted-foreground">
                              No input fields configured.
                            </p>
                          ) : (
                            <div className="overflow-x-auto">
                              <table className="w-full text-xs">
                                <thead>
                                  <tr className="border-b border-border/70 text-start uppercase tracking-wide text-muted-foreground">
                                    <th className="pb-2 pe-3 text-start font-semibold">Field</th>
                                    <th className="pb-2 pe-3 text-start font-semibold">Label</th>
                                    <th className="pb-2 pe-3 text-start font-semibold">Order</th>
                                    <th className="pb-2 pe-3 text-start font-semibold">Required</th>
                                    <th className="pb-2 pe-3 text-start font-semibold">Pattern</th>
                                    <th className="pb-2 text-end font-semibold">
                                      <span className="sr-only">Actions</span>
                                    </th>
                                  </tr>
                                </thead>
                                <tbody className="divide-y divide-border/60">
                                  {service.input_fields.map((field) => (
                                    <tr key={field.id}>
                                      <td className="py-2.5 pe-3 font-mono">{field.name}</td>
                                      <td className="py-2.5 pe-3">{field.label}</td>
                                      <td className="py-2.5 pe-3">{field.display_order}</td>
                                      <td className="py-2.5 pe-3">
                                        {field.is_required ? 'Yes' : 'No'}
                                      </td>
                                      <td className="max-w-48 truncate py-2.5 pe-3 font-mono text-muted-foreground">
                                        {field.validation_pattern ?? '—'}
                                      </td>
                                      <td className="py-2.5 text-end">
                                        <div className="inline-flex items-center gap-1">
                                          <Button
                                            variant="ghost"
                                            size="icon-sm"
                                            aria-label={`Edit field ${field.name}`}
                                            onClick={() =>
                                              setModal({
                                                type: 'edit-field',
                                                publicId: service.public_id,
                                                field,
                                              })
                                            }
                                          >
                                            <Edit3 />
                                          </Button>
                                          <Button
                                            variant="ghost"
                                            size="icon-sm"
                                            className="text-destructive hover:text-destructive"
                                            aria-label={`Delete field ${field.name}`}
                                            onClick={() =>
                                              setModal({
                                                type: 'delete-field',
                                                publicId: service.public_id,
                                                field,
                                              })
                                            }
                                          >
                                            <Trash2 />
                                          </Button>
                                        </div>
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}
                        </div>
                      </div>
                    ))
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      <BillerFormDialog
        open={modal?.type === 'create-biller' || modal?.type === 'edit-biller'}
        biller={modal?.type === 'edit-biller' ? modal.biller : undefined}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        loading={pending}
        onSubmit={(payload) => {
          if (modal?.type === 'edit-biller') {
            return run(
              () =>
                adminService.updateBiller(modal.biller.code, {
                  name: payload.name,
                  category: payload.category,
                  integration_style: payload.integration_style,
                }),
              'Biller updated.',
            );
          }
          return run(() => adminService.createBiller(payload), 'Biller created.');
        }}
      />

      <ServiceFormDialog
        open={modal?.type === 'create-service' || modal?.type === 'edit-service'}
        billerCode={modal?.type === 'create-service' ? modal.billerCode : undefined}
        service={modal?.type === 'edit-service' ? modal.service : undefined}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        loading={pending}
        onSubmit={(payload) => {
          if (modal?.type === 'edit-service') {
            return run(
              () =>
                adminService.updateService(modal.service.public_id, {
                  name: payload.name,
                  identifier_field: payload.identifier_field,
                  min_amount: payload.min_amount,
                  max_amount: payload.max_amount,
                  customer_sets_amount: payload.customer_sets_amount,
                }),
              'Service updated.',
            );
          }
          if (modal?.type === 'create-service') {
            return run(
              async () => {
                await adminService.createService(modal.billerCode, {
                  public_id: payload.public_id,
                  name: payload.name,
                  identifier_field: payload.identifier_field,
                  min_amount: payload.min_amount,
                  max_amount: payload.max_amount,
                  customer_sets_amount: payload.customer_sets_amount,
                });
                await adminService.addInputField(payload.public_id, {
                  name: payload.identifier_field,
                  label: identifierFieldLabel(payload.identifier_field),
                  display_order: 1,
                  is_required: true,
                  validation_pattern: null,
                });
              },
              'Service created.',
            );
          }
          return Promise.resolve(false);
        }}
      />

      <FieldFormDialog
        open={modal?.type === 'create-field' || modal?.type === 'edit-field'}
        field={modal?.type === 'edit-field' ? modal.field : undefined}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        loading={pending}
        onSubmit={(payload) => {
          if (modal?.type === 'edit-field') {
            return run(
              () => adminService.updateInputField(modal.field.id, payload),
              'Input field updated.',
            );
          }
          if (modal?.type === 'create-field') {
            return run(
              () => adminService.addInputField(modal.publicId, payload),
              'Input field added.',
            );
          }
          return Promise.resolve(false);
        }}
      />

      <CatalogFeeRuleDialog
        open={modal?.type === 'configure-fee'}
        feeKey={modal?.type === 'configure-fee' ? modal.service.public_id : undefined}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        loading={pending}
        onSubmit={(key, reason, rule) =>
          run(
            () => adminService.updateFeeRule(key, reason, rule),
            'Fee rule saved.',
          )
        }
      />

      <ConfirmDialog
        open={modal?.type === 'toggle-biller'}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        title={
          modal?.type === 'toggle-biller'
            ? `${modal.biller.active ? 'Deactivate' : 'Activate'} ${modal.biller.name}?`
            : ''
        }
        description={
          modal?.type === 'toggle-biller'
            ? modal.biller.active
              ? 'Customers will no longer see this biller or its services in the public catalog.'
              : 'This biller and its active services become visible in the public catalog.'
            : undefined
        }
        confirmLabel={modal?.type === 'toggle-biller' && modal.biller.active ? 'Deactivate' : 'Activate'}
        loading={pending}
        destructive={modal?.type === 'toggle-biller' && modal.biller.active}
        onConfirm={() => {
          if (modal?.type === 'toggle-biller') {
            const next = !modal.biller.active;
            void run(
              () => adminService.setBillerActive(modal.biller.code, next),
              next ? 'Biller activated.' : 'Biller deactivated.',
            );
          }
        }}
      />

      <ConfirmDialog
        open={modal?.type === 'toggle-service'}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        title={
          modal?.type === 'toggle-service'
            ? `${modal.service.active ? 'Deactivate' : 'Activate'} ${modal.service.name}?`
            : ''
        }
        description={
          modal?.type === 'toggle-service'
            ? modal.service.active
              ? 'Customers will no longer see this service in the public catalog.'
              : 'This service becomes visible in the public catalog while its biller is active.'
            : undefined
        }
        confirmLabel={
          modal?.type === 'toggle-service' && modal.service.active ? 'Deactivate' : 'Activate'
        }
        loading={pending}
        destructive={modal?.type === 'toggle-service' && modal.service.active}
        onConfirm={() => {
          if (modal?.type === 'toggle-service') {
            const next = !modal.service.active;
            void run(
              () => adminService.setServiceActive(modal.service.public_id, next),
              next ? 'Service activated.' : 'Service deactivated.',
            );
          }
        }}
      />

      <ConfirmDialog
        open={modal?.type === 'delete-field'}
        onOpenChange={(open) => {
          if (!open && !pending) setModal(null);
        }}
        title={
          modal?.type === 'delete-field' ? `Delete field ${modal.field.name}?` : 'Delete field?'
        }
        description="Customers will no longer be asked for this input on future inquiries. This cannot be undone."
        confirmLabel="Delete field"
        loading={pending}
        destructive
        onConfirm={() => {
          if (modal?.type === 'delete-field') {
            void run(
              () => adminService.removeInputField(modal.field.id),
              'Input field deleted.',
            );
          }
        }}
      />
    </div>
  );
}

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, ChevronLeft, CreditCard, Info, ReceiptText } from 'lucide-react';
import { EmptyState, LoadError } from '@/components/common/States';
import { PageHeader } from '@/components/common/PageHeader';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { getCategoryMeta } from '@/features/billers/catalogMeta';
import { ServicePaymentForm } from '@/features/billers/ServicePaymentForm';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { normalizeApiError } from '@/lib/apiError';
import { formatMoney } from '@/lib/money';
import { useQueryKeys } from '@/lib/portalQuery';
import { catalogService as defaultCatalogService } from '@/services/catalog';
import { paymentsService as defaultPaymentsService } from '@/services/payments';
import { customerPortalPaths, type PortalPaths } from '@/routes/paths';
import type { Biller } from '@/types/api';

type CatalogApi = typeof defaultCatalogService;
type PaymentsApi = typeof defaultPaymentsService;

export function PayBillsPage({
  catalog = defaultCatalogService,
  payments = defaultPaymentsService,
  portalPaths = customerPortalPaths,
  title = 'Pay bills',
  description = 'Select an active biller and service, review the inquiry with fees, then confirm your payment.',
}: {
  catalog?: CatalogApi;
  payments?: PaymentsApi;
  portalPaths?: PortalPaths;
  title?: string;
  description?: string;
} = {}) {
  useDocumentTitle(title);
  const queryKeys = useQueryKeys();
  const [selectedBillerCode, setSelectedBillerCode] = useState<string | null>(null);
  const [selectedServiceId, setSelectedServiceId] = useState<string | null>(null);

  const billersQuery = useQuery({
    queryKey: queryKeys.billers,
    queryFn: catalog.getBillers,
  });

  const billers = billersQuery.data ?? [];
  const selectedBiller = billers.find((biller) => biller.code === selectedBillerCode) ?? null;
  const selectedService =
    selectedBiller?.services.find((service) => service.public_id === selectedServiceId) ?? null;

  const selectBiller = (biller: Biller) => {
    setSelectedBillerCode(biller.code);
    setSelectedServiceId(null);
  };

  const resetToBillers = () => {
    setSelectedBillerCode(null);
    setSelectedServiceId(null);
  };

  const renderBillerSelection = () => (
    <>
      <Card>
        <CardHeader>
          <CardTitle>Choose a biller</CardTitle>
          <CardDescription>
            Active billers and services are loaded from the PayLink catalog.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {billersQuery.isPending ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {Array.from({ length: 3 }).map((_, index) => (
                <div key={index} className="rounded-xl border border-border p-4">
                  <Skeleton className="mb-3 size-10 rounded-lg" />
                  <Skeleton className="mb-2 h-4 w-2/3" />
                  <Skeleton className="h-3 w-1/3" />
                </div>
              ))}
            </div>
          ) : billersQuery.isError ? (
            <LoadError
              title="Could not load billers"
              message={normalizeApiError(billersQuery.error).message}
              onRetry={() => void billersQuery.refetch()}
            />
          ) : billers.length === 0 ? (
            <EmptyState
              icon={CreditCard}
              title="No active billers are available"
              description="The PayLink catalog has no active services right now. Please check back later."
            />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {billers.map((biller) => {
                const meta = getCategoryMeta(biller.category);
                const Icon = meta.icon;
                const active = biller.code === selectedBillerCode;
                return (
                  <button
                    key={biller.code}
                    type="button"
                    onClick={() => selectBiller(biller)}
                    aria-pressed={active}
                    className={
                      active
                        ? 'group rounded-xl border border-primary bg-accent/50 p-4 text-start shadow-sm ring-2 ring-primary/20 transition-colors'
                        : 'group rounded-xl border border-border bg-card p-4 text-start shadow-sm transition-colors hover:border-primary/40 hover:bg-muted/40'
                    }
                  >
                    <div className="flex items-start justify-between gap-3">
                      <span
                        className={`flex size-10 items-center justify-center rounded-lg ring-1 ${meta.chipClass}`}
                      >
                        <Icon className={`size-5 ${meta.iconClass}`} aria-hidden="true" />
                      </span>
                      <Badge variant="neutral">{meta.label}</Badge>
                    </div>
                    <p className="mt-3 text-sm font-semibold text-foreground">{biller.name}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {biller.services.length}{' '}
                      {biller.services.length === 1 ? 'service' : 'services'} available
                    </p>
                  </button>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      {selectedBiller ? (
        <Card className="animate-fade-in">
          <CardHeader>
            <CardTitle>Choose a service · {selectedBiller.name}</CardTitle>
            <CardDescription>
              Select the bill or top-up service you want to pay.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {selectedBiller.services.length === 0 ? (
              <EmptyState
                icon={ReceiptText}
                title="No active services for this biller"
                description="This biller currently has no payable services in the public catalog."
              />
            ) : (
              <div className="grid gap-3 md:grid-cols-2">
                {selectedBiller.services.map((service) => (
                  <button
                    key={service.public_id}
                    type="button"
                    onClick={() => setSelectedServiceId(service.public_id)}
                    className="group flex items-center gap-4 rounded-xl border border-border bg-card p-4 text-start shadow-sm transition-all hover:border-primary/50 hover:bg-accent/30"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold text-foreground">{service.name}</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {service.customer_sets_amount
                          ? `You choose the amount · ${formatMoney(service.min_amount)} – ${formatMoney(service.max_amount)}`
                          : `Bill amount set by biller · allowed range ${formatMoney(service.min_amount)} – ${formatMoney(service.max_amount)}`}
                      </p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {service.input_fields.length}{' '}
                        {service.input_fields.length === 1 ? 'detail' : 'details'} required
                      </p>
                    </div>
                    <ArrowRight
                      className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5 rtl:rotate-180 rtl:group-hover:-translate-x-0.5"
                      aria-hidden="true"
                    />
                  </button>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      ) : null}
    </>
  );

  return (
    <div className="space-y-6">
      <PageHeader title={title} description={description} />

      {selectedBiller && selectedService ? (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-card px-4 py-3 shadow-sm">
            <div className="flex items-center gap-3">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setSelectedServiceId(null)}
              >
                <ChevronLeft className="rtl:rotate-180" />
                Change service
              </Button>
              <div className="hidden h-6 w-px bg-border sm:block" aria-hidden="true" />
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold">
                  {selectedBiller.name} · {selectedService.name}
                </p>
                <p className="text-xs text-muted-foreground">
                  {selectedBiller.code} · {selectedService.public_id}
                </p>
              </div>
            </div>
            <Button type="button" variant="ghost" size="sm" onClick={resetToBillers}>
              All billers
            </Button>
          </div>

          <ServicePaymentForm
            key={`${selectedBiller.code}:${selectedService.public_id}`}
            biller={selectedBiller}
            service={selectedService}
            onPayAnother={() => setSelectedServiceId(null)}
            payments={payments}
            portalPaths={portalPaths}
          />
        </div>
      ) : (
        renderBillerSelection()
      )}

      <div className="flex items-start gap-2 rounded-lg border border-border/70 bg-muted/40 px-4 py-3 text-xs leading-relaxed text-muted-foreground">
        <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <p>
          All amounts are decimal EGP values returned by the backend. Fees and totals are never
          calculated in the browser, and the amount is only editable for services that explicitly
          allow customer-defined amounts.
        </p>
      </div>
    </div>
  );
}

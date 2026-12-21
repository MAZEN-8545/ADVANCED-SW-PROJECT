import { PaymentDetailsPage } from '@/pages/PaymentDetailsPage';
import { agentPortalPaths } from '@/routes/paths';
import { agentCatalogService, agentPaymentsService } from '@/services/agent';

export function AgentPaymentDetailsPage() {
  return (
    <PaymentDetailsPage
      payments={agentPaymentsService}
      catalog={agentCatalogService}
      portalPaths={agentPortalPaths}
    />
  );
}

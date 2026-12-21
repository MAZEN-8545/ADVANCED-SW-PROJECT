import { PaymentHistoryPage } from '@/pages/PaymentHistoryPage';
import { agentPortalPaths } from '@/routes/paths';
import { agentCatalogService, agentPaymentsService } from '@/services/agent';

export function AgentPaymentHistoryPage() {
  return (
    <PaymentHistoryPage
      payments={agentPaymentsService}
      catalog={agentCatalogService}
      portalPaths={agentPortalPaths}
    />
  );
}

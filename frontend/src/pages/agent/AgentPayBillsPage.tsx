import { PayBillsPage } from '@/pages/PayBillsPage';
import { agentPortalPaths } from '@/routes/paths';
import { agentCatalogService, agentPaymentsService } from '@/services/agent';

export function AgentPayBillsPage() {
  return (
    <PayBillsPage
      catalog={agentCatalogService}
      payments={agentPaymentsService}
      portalPaths={agentPortalPaths}
      title="Pay bills for a customer"
      description="Select an active biller and service, review the inquiry and fees, then confirm. The total is charged to your agent wallet and commission is credited on completion."
    />
  );
}

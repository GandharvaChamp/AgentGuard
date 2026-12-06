import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppLayout } from "@/components/layout/AppLayout";
import { OverviewPage } from "@/pages/OverviewPage";
import { AgentsPage } from "@/pages/AgentsPage";
import { PoliciesPage } from "@/pages/PoliciesPage";
import { ApprovalsPage } from "@/pages/ApprovalsPage";
import { AssurancePage } from "@/pages/AssurancePage";
import { AuditPage } from "@/pages/AuditPage";
import { ProcurementAgentPage } from "@/pages/ProcurementAgentPage";

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppLayout />}>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/policies" element={<PoliciesPage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/assurance" element={<AssurancePage />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="/agent" element={<ProcurementAgentPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

export default App;

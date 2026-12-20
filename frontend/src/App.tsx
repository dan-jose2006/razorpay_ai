import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import AuthGate from "./components/AuthGate";
import Layout from "./components/Layout";
import RecoverCodeIntro from "./components/RecoverCodeIntro";
import AgentPage from "./pages/AgentPage";
import AnalyticsPage from "./pages/AnalyticsPage";
import AuditPage from "./pages/AuditPage";
import BatchPage from "./pages/BatchPage";
import DiagnosisPage from "./pages/DiagnosisPage";
import LandingPage from "./pages/LandingPage";
import OverviewPage from "./pages/OverviewPage";
import RecoveryPage from "./pages/RecoveryPage";
import SettingsPage from "./pages/SettingsPage";
import TransactionsPage from "./pages/TransactionsPage";

export default function App() {
  return (
    <>
      <RecoverCodeIntro />
      <BrowserRouter>
        <AuthGate>
          <Routes>
          <Route path="/" element={<LandingPage />} />

          <Route path="/app" element={<Layout />}>
            <Route index element={<OverviewPage />} />
            <Route path="transactions" element={<TransactionsPage />} />
            <Route path="diagnosis" element={<DiagnosisPage />} />
            <Route path="recovery" element={<RecoveryPage />} />
            <Route path="batch" element={<BatchPage />} />
            <Route path="agent" element={<AgentPage />} />
            <Route path="analytics" element={<AnalyticsPage />} />
            <Route path="audit" element={<AuditPage />} />
            <Route path="settings" element={<SettingsPage />} />
          </Route>

          {/* Backwards-compatible redirects */}
          <Route path="/dashboard" element={<Navigate to="/app" replace />} />
          <Route path="/transactions" element={<Navigate to="/app/transactions" replace />} />
          <Route path="/diagnosis" element={<Navigate to="/app/diagnosis" replace />} />
          <Route path="/recovery" element={<Navigate to="/app/recovery" replace />} />
          <Route path="/agent" element={<Navigate to="/app/agent" replace />} />
          <Route path="/analytics" element={<Navigate to="/app/analytics" replace />} />
          <Route path="/audit" element={<Navigate to="/app/audit" replace />} />
          <Route path="/settings" element={<Navigate to="/app/settings" replace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </AuthGate>
      </BrowserRouter>
    </>
  );
}

import axios from "axios";

import type {
  AgentStatus,
  AnalyticsOverview,
  AuditFacets,
  AuditListResponse,
  AuditQuery,
  AuditVerifyResponse,
  BatchRunReport,
  DashboardOverview,
  DegradationStatus,
  DiagnosisResponse,
  HealthResponse,
  OrderTimelineResponse,
  PredictionResponse,
  RecoveryAction,
  RecoveryListResponse,
  RecoveryQuery,
  RecoverySummary,
  SafetyDemoCheck,
  ScenariosSummary,
  SettingsResponse,
  SimulatedCallResponse,
  TransactionDetail,
  TransactionFacets,
  TransactionListResponse,
  TransactionQuery,
  VoiceScriptResponse,
  VoiceSummary,
} from "../types";

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "/api",
  timeout: 60000,
});

export const API_KEY_STORAGE_KEY = "recoverai_api_key";

export function getStoredApiKey(): string | null {
  try {
    const value = window.localStorage.getItem(API_KEY_STORAGE_KEY);
    return value && value.trim() ? value.trim() : null;
  } catch {
    return null;
  }
}

export function setStoredApiKey(token: string): void {
  try {
    window.localStorage.setItem(API_KEY_STORAGE_KEY, token);
  } catch {
    // Storage can be blocked in private windows; the in-memory header is not required.
  }
}

export function clearStoredApiKey(): void {
  try {
    window.localStorage.removeItem(API_KEY_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
}

api.interceptors.request.use((config) => {
  const token = getStoredApiKey();
  if (token) {
    config.headers.set("X-API-Key", token);
  }
  return config;
});

export function getApiError(err: unknown, fallback: string): string {
  if (axios.isAxiosError(err)) {
    if (!err.response) {
      if (err.code === "ECONNABORTED") {
        return "Server unreachable or timed out waiting for the backend API on port 8000.";
      }
      return "Server unreachable: could not connect to the backend API on port 8000.";
    }
    const status = err.response.status;
    const detail = err.response.data?.detail;
    let message = "";
    if (typeof detail === "string" && detail.trim()) {
      message = detail.trim();
    } else if (detail && typeof detail === "object" && "message" in detail) {
      const m = (detail as { message?: unknown }).message;
      if (typeof m === "string" && m.trim()) message = m.trim();
    } else if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: unknown };
      if (typeof first?.msg === "string" && first.msg.trim()) message = first.msg.trim();
    } else if (typeof err.response.data?.message === "string" && err.response.data.message.trim()) {
      message = err.response.data.message.trim();
    }
    const safeMessage = (message || fallback).slice(0, 220);
    return `Server returned an error (HTTP ${status}): ${safeMessage}`;
  }
  return fallback;
}

export async function fetchOverview(): Promise<DashboardOverview> {
  const { data } = await api.get<DashboardOverview>("/dashboard/overview");
  return data;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const { data } = await api.get<HealthResponse>("/health");
  return data;
}

export async function fetchTransactions(params: TransactionQuery): Promise<TransactionListResponse> {
  const { data } = await api.get<TransactionListResponse>("/transactions", { params });
  return data;
}

export async function fetchTransactionDetail(id: number): Promise<TransactionDetail> {
  const { data } = await api.get<TransactionDetail>(`/transactions/${id}`);
  return data;
}

export async function fetchTransactionFacets(): Promise<TransactionFacets> {
  const { data } = await api.get<TransactionFacets>("/transactions/facets");
  return data;
}

// ----------------------------- ML / AI -----------------------------

export async function fetchPrediction(transactionId: number): Promise<PredictionResponse> {
  const { data } = await api.get<PredictionResponse>(`/predictions/${transactionId}`);
  return data;
}

export async function createPrediction(transactionId: number): Promise<PredictionResponse> {
  const { data } = await api.post<PredictionResponse>(`/predictions/${transactionId}`);
  return data;
}

export async function fetchDiagnosis(transactionId: number): Promise<DiagnosisResponse> {
  const { data } = await api.get<DiagnosisResponse>(`/diagnosis/${transactionId}`);
  return data;
}

export async function createDiagnosis(transactionId: number): Promise<DiagnosisResponse> {
  const { data } = await api.post<DiagnosisResponse>(`/diagnosis/${transactionId}`);
  return data;
}

// ----------------------------- Recovery -----------------------------

export async function fetchRecovery(params: RecoveryQuery): Promise<RecoveryListResponse> {
  const { data } = await api.get<RecoveryListResponse>("/recovery", { params });
  return data;
}

export async function fetchRecoverySummary(): Promise<RecoverySummary> {
  const { data } = await api.get<RecoverySummary>("/recovery/summary");
  return data;
}

export async function recommendRecovery(
  transactionId: number,
  actionType?: string,
): Promise<RecoveryAction> {
  const body = actionType ? { action_type: actionType } : {};
  const { data } = await api.post<RecoveryAction>(`/recovery/${transactionId}/recommend`, body);
  return data;
}

export async function approveRecovery(
  actionId: number,
  approver: string,
  note?: string,
): Promise<RecoveryAction> {
  const { data } = await api.post<RecoveryAction>(`/recovery/${actionId}/approve`, {
    approver,
    note: note || undefined,
  });
  return data;
}

export async function executeRecovery(actionId: number, actor = "human_operator"): Promise<RecoveryAction> {
  const { data } = await api.post<RecoveryAction>(`/recovery/${actionId}/execute`, { actor });
  return data;
}

export async function cancelRecovery(
  actionId: number,
  reason: string,
  actor = "human_operator",
): Promise<RecoveryAction> {
  const { data } = await api.post<RecoveryAction>(`/recovery/${actionId}/cancel`, { reason, actor });
  return data;
}

// ----------------------------- Agent -----------------------------

export async function fetchAgentStatus(): Promise<AgentStatus> {
  const { data } = await api.get<AgentStatus>("/agent/status");
  return data;
}

export async function pauseAgent(actor = "human_operator"): Promise<AgentStatus> {
  const { data } = await api.post<AgentStatus>("/agent/pause", { actor });
  return data;
}

export async function resumeAgent(actor = "human_operator"): Promise<AgentStatus> {
  const { data } = await api.post<AgentStatus>("/agent/resume", { actor });
  return data;
}

// ----------------------------- Audit -----------------------------

export async function fetchAudit(params: AuditQuery): Promise<AuditListResponse> {
  const { data } = await api.get<AuditListResponse>("/audit", { params });
  return data;
}

export async function fetchAuditFacets(): Promise<AuditFacets> {
  const { data } = await api.get<AuditFacets>("/audit/facets");
  return data;
}

export async function verifyAuditChain(): Promise<AuditVerifyResponse> {
  const { data } = await api.get<AuditVerifyResponse>("/audit/verify");
  return data;
}

// ----------------------------- Analytics / Settings -----------------------------

export async function fetchAnalyticsOverview(): Promise<AnalyticsOverview> {
  const { data } = await api.get<AnalyticsOverview>("/analytics/overview");
  return data;
}

export async function fetchSettings(): Promise<SettingsResponse> {
  const { data } = await api.get<SettingsResponse>("/settings");
  return data;
}

// ----------------------------- Batch, Safety Demo, Scenarios & Timeline -----------------------------

export async function runBatchSimulation(params: {
  size: number;
  seed: number;
  holdout_rate?: number;
  profile: "demo" | "strict";
}): Promise<BatchRunReport> {
  const { data } = await api.post<BatchRunReport>("/batch/run", params);
  return data;
}

export async function fetchLatestBatch(): Promise<{ available: boolean; batch: BatchRunReport | null }> {
  const { data } = await api.get<{ available: boolean; batch: BatchRunReport | null }>("/batch/latest");
  return data;
}

export async function runSafetyDemo(): Promise<{ checks: SafetyDemoCheck[] }> {
  const { data } = await api.post<{ checks: SafetyDemoCheck[] }>("/batch/safety-demo");
  return data;
}

export async function fetchScenariosSummary(): Promise<ScenariosSummary> {
  const { data } = await api.get<ScenariosSummary>("/scenarios/summary");
  return data;
}

export async function updatePromiseStatus(
  promiseId: number,
  status: "pending" | "kept" | "broken",
): Promise<{ id: number; status: string }> {
  const { data } = await api.patch<{ id: number; status: string }>(`/promises/${promiseId}`, { status });
  return data;
}

export async function fetchOrderTimeline(orderId: string): Promise<OrderTimelineResponse> {
  const { data } = await api.get<OrderTimelineResponse>(`/orders/${encodeURIComponent(orderId)}/timeline`);
  return data;
}

// ----------------------------- Phase 2: Degradation -----------------------------

export async function fetchDegradationStatus(): Promise<DegradationStatus> {
  const { data } = await api.get<DegradationStatus>("/degradation/status");
  return data;
}

export async function detectDegradation(): Promise<DegradationStatus> {
  const { data } = await api.post<DegradationStatus>("/degradation/detect");
  return data;
}

export async function injectDegradation(params?: {
  method?: "netbanking" | "card" | "upi" | "wallet";
  dropped_rate_pct?: number;
  baseline_rate_pct?: number;
}): Promise<DegradationStatus & { injected?: Record<string, unknown> }> {
  const { data } = await api.post("/degradation/inject", params ?? {});
  return data;
}

export async function overrideDegradation(params: {
  action: "clear" | "pause_detection" | "resume_detection";
  method?: string;
  reason?: string;
}): Promise<Record<string, unknown>> {
  const { data } = await api.post("/degradation/override", params);
  return data;
}

// ----------------------------- Phase 3: Voice (simulated) -----------------------------

export async function fetchVoiceSummary(): Promise<VoiceSummary> {
  const { data } = await api.get<VoiceSummary>("/voice/summary");
  return data;
}

export async function fetchVoiceScript(
  transactionId: number,
  language: "en" | "hi" | "hinglish",
): Promise<VoiceScriptResponse> {
  const { data } = await api.get<VoiceScriptResponse>("/voice/script", {
    params: { transaction_id: transactionId, language },
  });
  return data;
}

export async function simulateVoiceCall(params: {
  transaction_id: number;
  outcome: "answered" | "promise_captured" | "opted_out" | "voicemail" | "no_answer";
  language: "en" | "hi" | "hinglish";
  confirm_high_value?: boolean;
}): Promise<SimulatedCallResponse> {
  const { data } = await api.post<SimulatedCallResponse>("/voice/calls/simulate", params);
  return data;
}

export async function previewRecoveryMessage(params: {
  transaction_id: number;
  action_type: string;
  language: "en" | "hi" | "hinglish";
}): Promise<{ language: string; subject: string; body: string }> {
  const { data } = await api.post<{ language: string; subject: string; body: string }>(
    "/recovery/preview-message",
    params,
  );
  return data;
}

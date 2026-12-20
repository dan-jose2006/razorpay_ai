export interface OverviewMetrics {
  total_transactions: number;
  total_orders: number;
  successful_payments: number;
  failed_payments: number;
  pending_payments: number;
  revenue_at_risk_paise: number;
  at_risk_orders: number;
  verified_recovered_revenue_paise: number;
  recovered_orders: number;
  recovery_rate_percent: number;
  active_workflows: number;
  observation_window_days: number;
  recovered_in_window_orders: number;
  completed_failed_orders: number;
  unresolved_failed_orders: number;
}

export interface DailyTrendPoint {
  date: string;
  at_risk_paise: number;
  recovered_paise: number;
  recovered_count: number;
  successful: number;
  failed: number;
}

export interface PaymentMethodSlice {
  method: string;
  count: number;
  amount_paise: number;
}

export interface RecoveryByCategoryPoint {
  category: string;
  failed_orders: number;
  recovered_orders: number;
  recovery_rate_percent: number;
}

export interface RecoveryTimeBucket {
  bucket: string;
  count: number;
}

export interface SourceMixItem {
  source: string;
  is_synthetic: boolean;
  transactions: number;
  amount_paise: number;
}

export interface LatestBatchSummary {
  id: number;
  batch_size: number;
  profile: string;
  gross_recovered_paise: number;
  holdout_recovered_paise: number;
  holdout_rate_percent: number;
  treated_recovered_paise: number;
  treated_rate_percent: number;
  incremental_recovered_paise: number;
  incremental_lift_percent: number;
  created_at: string | null;
}

export interface ScenarioRiskItem {
  scenario: string;
  orders: number;
  amount_paise: number;
}

export interface SafetyStatusSummary {
  agent_paused: boolean;
  contacts_used_today: number;
  daily_contact_cap: number;
  budget_used_today_paise: number;
  daily_budget_cap_paise: number;
  audit_chain_verified: boolean;
  audit_checked_entries: number;
}

export interface DashboardOverview {
  metrics: OverviewMetrics;
  daily_trend: DailyTrendPoint[];
  payment_method_distribution: PaymentMethodSlice[];
  recovery_by_category: RecoveryByCategoryPoint[];
  recovery_time_distribution: RecoveryTimeBucket[];
  source_mix: SourceMixItem[];
  latest_batch?: LatestBatchSummary | null;
  revenue_at_risk_by_scenario?: ScenarioRiskItem[];
  safety_status?: SafetyStatusSummary | null;
  generated_at: string;
}

export interface HealthResponse {
  status: string;
  app: string;
  version: string;
  environment: string;
  database: {
    connected: boolean;
    dialect: string;
  };
  ai: {
    provider: string;
    configured: boolean;
    model_configured: boolean;
    model_name: string | null;
    integration_phase: string;
    availability?: string;
    last_error_type?: string | null;
    consecutive_failures?: number;
  };
  payments: {
    provider: string;
    mode: string;
    configured: boolean;
    webhook_configured: boolean;
    integration_phase: string;
    test_mode?: boolean;
    key_mode?: string;
    live_keys_blocked?: boolean;
    payment_links_supported?: boolean;
  };
  timestamp: string;
}

export interface CustomerBrief {
  id: number;
  name: string;
  email: string;
  notification_consent: boolean;
  opted_out: boolean;
}

export interface Transaction {
  id: number;
  payment_id: string;
  order_id: string;
  customer: CustomerBrief;
  amount_paise: number;
  currency: string;
  payment_status: string;
  payment_method: string | null;
  failure_code: string | null;
  failure_description: string | null;
  failure_category: string | null;
  failure_classified_at: string | null;
  attempt_number: number;
  scenario?: string | null;
  source: string;
  is_synthetic: boolean;
  created_at: string;
  updated_at: string;
}

export interface OrderSummary {
  order_id: string;
  attempts_count: number;
  first_attempt_at: string;
  latest_attempt_at: string;
  latest_status: string;
  at_risk: boolean;
  recovered: boolean;
  recovered_at: string | null;
}

export interface TransactionDetail extends Transaction {
  order: OrderSummary;
  attempts: Transaction[];
}

export interface TransactionListResponse {
  items: Transaction[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface TransactionFacets {
  statuses: string[];
  methods: string[];
  failure_categories: string[];
  sources: string[];
  min_created_at: string | null;
  max_created_at: string | null;
  total: number;
}

export interface TransactionQuery {
  page: number;
  page_size: number;
  search?: string;
  status?: string;
  method?: string;
  failure_category?: string;
  source?: string;
  scenario?: string;
  date_from?: string;
  date_to?: string;
  sort_by?: string;
  sort_order?: "asc" | "desc";
}

// ----------------------------- Prediction / Diagnosis -----------------------------

export interface PredictionResponse {
  prediction_id: number;
  transaction_id: number;
  recovery_probability: number;
  risk_category: "low" | "medium" | "high";
  model_version: string;
  recommended_strategy: string;
  prediction_timestamp: string;
  feature_snapshot: Record<string, unknown>;
}

export interface ObservedTransaction {
  payment_id: string;
  order_id: string;
  amount_paise: number;
  currency: string;
  payment_method: string | null;
  payment_status: string;
  attempt_number: number;
  failure_code: string | null;
  failure_description: string | null;
  failure_category: string | null;
  failure_classified_at: string | null;
  failed_at: string;
  source: string;
  is_synthetic: boolean;
  gateway_failure_reason_present: boolean;
}

export interface ObservedAttempt {
  payment_id: string;
  attempt_number: number;
  payment_status: string;
  payment_method: string | null;
  failure_code: string | null;
  failure_category: string | null;
  created_at: string;
}

export interface DiagnosisResponse {
  diagnosis_id: number;
  transaction_id: number;
  provider: string;
  model_name: string | null;
  fallback_used: boolean;
  fallback_reason: string | null;
  diagnosis: string;
  evidence: string[];
  confidence: "low" | "medium" | "high";
  recommended_action: string;
  reasoning: string;
  requires_human_approval: boolean;
  ml_recovery_probability: number | null;
  ml_model_version: string | null;
  created_at: string;
  observed: {
    transaction: ObservedTransaction;
    previous_attempts: ObservedAttempt[];
    customer_history: {
      notification_consent: boolean;
      opted_out: boolean;
      earlier_attempts: number;
      earlier_successes: number;
      earlier_failures: number;
      previous_success_rate: number;
    };
  };
}

// ----------------------------- Recovery -----------------------------

export interface RecoveryAction {
  id: number;
  transaction_id: number;
  action_type: string;
  action_status: string;
  recommended_reason: string;
  scheduled_at: string | null;
  executed_at: string | null;
  completed_at: string | null;
  outcome: string | null;
  idempotency_key: string;
  policy_result: string | null;
  approved_by: string | null;
  approved_at: string | null;
  approval_note: string | null;
  execution_result: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface RecoveryListResponse {
  items: RecoveryAction[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface RecoveryQuery {
  page: number;
  page_size: number;
  transaction_id?: number;
  action_type?: string;
  action_status?: string;
}

export interface VerifiedRecovery {
  order_id: string;
  amount_paise: number;
  recovered_at: string | null;
  first_failure_at: string | null;
  first_failure_category: string | null;
  customer_name: string | null;
  source: string;
  is_synthetic: boolean;
}

export interface RecoverySummary {
  counts_by_status: Record<string, number>;
  counts_by_type: Record<string, number>;
  pending_approvals: number;
  approved_actions: number;
  scheduled_reminders: number;
  executed_notifications: number;
  blocked_actions: number;
  failed_actions: number;
  cancelled_actions: number;
  completed_actions: number;
  active_workflows: number;
  verified_recovered_orders: number;
  verified_recovered_revenue_paise: number;
  recent_verified_recoveries: VerifiedRecovery[];
  payment_links: {
    total: number;
    open: number;
    by_status: Record<string, number>;
    by_provider: Record<string, number>;
  };
}

// ----------------------------- Agent -----------------------------

export interface AgentDecision {
  id: number;
  transaction_id: number | null;
  actor_type: string;
  event_type: string;
  previous_state: string | null;
  new_state: string | null;
  decision_reason: string | null;
  policy_result: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface AgentStatus {
  paused: boolean;
  status: string;
  updated_at: string;
  active_workflows: number;
  pending_approvals: number;
  approved_actions: number;
  proposed_actions: number;
  blocked_actions: number;
  executed_actions: number;
  failed_actions: number;
  cancelled_actions: number;
  total_actions: number;
  status_counts: Record<string, number>;
  action_type_counts: Record<string, number>;
  workflow_stages?: {
    queued: number;
    awaiting_approval: number;
    executing: number;
    waiting_for_payment: number;
    recovered: number;
    stopped: number;
  };
  recent_decisions: AgentDecision[];
}

// ----------------------------- Audit -----------------------------

export interface AuditLog {
  id: number;
  transaction_id: number | null;
  actor_type: string;
  event_type: string;
  previous_state: string | null;
  new_state: string | null;
  decision_reason: string | null;
  policy_result: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface AuditListResponse {
  items: AuditLog[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface AuditFacets {
  event_types: string[];
  actor_types: string[];
  policy_results: string[];
}

export interface AuditVerifyResponse {
  verified: boolean;
  checked_entries: number;
  total_entries: number;
  broken_at_id: number | null;
  reason: string | null;
  latest_hash: string | null;
}

export interface BatchRunReport {
  id?: number;
  created_at?: string | null;
  batch_size: number;
  seed: number;
  profile: string;
  dry_run: boolean;
  revenue_at_risk_paise: number;
  gross_recovered_paise: number;
  net_recovered_paise: number;
  contact_cost_paise: number;
  recovery_rate_percent: number;
  revenue_at_risk_inr: number;
  gross_recovered_inr: number;
  net_recovered_inr: number;
  contact_cost_inr: number;
  cost_per_recovered_rupee: number;
  contacts_per_recovery: number;
  avg_time_to_recovery_hours: number;
  holdout: {
    count: number;
    recovered_count: number;
    at_risk_paise: number;
    recovered_paise: number;
    recovery_rate_percent: number;
    ci_95_percent?: [number, number];
    low_sample_warning?: boolean;
    recovered_inr: number;
  };
  treated: {
    count: number;
    recovered_count: number;
    at_risk_paise: number;
    recovered_paise: number;
    recovery_rate_percent: number;
    ci_95_percent?: [number, number];
    recovered_inr: number;
  };
  holdout_rate?: number;
  incremental_recovered_paise: number;
  incremental_recovered_inr: number;
  incremental_recovery_lift_percent: number;
  incremental_lift_ci_95_percent?: [number, number];
  simulation_assumptions?: {
    outcome_model: string;
    contact_cost_paise_per_channel: Record<string, number>;
    attribution_window_days: number;
    disclaimer: string;
  };
  contacts_sent: number;
  human_escalations: number;
  budget_halted: boolean;
  interventions: Record<string, number>;
  stopped_by_rule: Record<string, number>;
  by_segment: Record<
    string,
    { total: number; recovered: number; at_risk_paise: number; recovered_paise: number }
  >;
  audit_chain: AuditVerifyResponse;
}

export interface SafetyDemoCheck {
  rule: string;
  label: string;
  triggered: boolean;
  rule_codes: string[];
  reason: string;
  audit_log_id: number;
}

export interface OrderTimelineStep {
  stage: string;
  label: string;
  completed: boolean;
  timestamp: string | null;
  amount_paise: number;
  detail: string;
  audit_log_id: number | null;
}

export interface OrderTimelineCheckoutSession {
  session_id: string;
  drop_stage: string | null;
  recovery_status: string;
  holdout_group: boolean;
  is_synthetic: boolean;
}

export interface OrderTimelinePaymentLink {
  id: number;
  short_url: string;
  provider: string;
  provider_link_id: string;
  status: string;
  amount_paise: number;
  is_simulated: boolean;
  created_at: string | null;
}

export interface OrderTimelineResponse {
  order_id: string;
  amount_paise: number;
  is_holdout: boolean;
  verified_recovered: boolean;
  reconciliation?: boolean;
  checkout_session?: OrderTimelineCheckoutSession | null;
  payment_link?: OrderTimelinePaymentLink | null;
  steps: OrderTimelineStep[];
}

export interface DegradationAlert {
  id: number;
  method: string;
  status: string;
  window_minutes: number;
  baseline_minutes: number;
  baseline_rate_pct: number;
  current_rate_pct: number;
  drop_pct: number;
  baseline_sample: number;
  current_sample: number;
  z_score: number;
  alternate_rail: string;
  strategy_switch: string;
  detected_at: string | null;
  cleared_at: string | null;
  override_by: string | null;
  override_reason: string | null;
  is_simulated: boolean;
}

export interface DegradationSeriesPoint {
  bucket_start: string;
  bucket_minutes: number;
  method: string;
  total: number;
  succeeded: number;
  success_rate_pct: number;
}

export interface DegradationStatus {
  enabled: boolean;
  evaluated_at: string;
  config: {
    window_minutes: number;
    baseline_minutes: number;
    min_samples: number;
    baseline_min_samples: number;
    drop_threshold_pct: number;
    z_threshold: number;
    hysteresis_pct: number;
  };
  active_alerts: DegradationAlert[];
  alerts: DegradationAlert[];
  series: DegradationSeriesPoint[];
  alternate_rails: Record<string, string>;
}

export interface VoiceCallRecord {
  id: number;
  transaction_id: number | null;
  order_id: string;
  customer_id: number | null;
  language: string;
  script_text: string;
  outcome: string;
  attempt_number: number;
  duration_seconds: number;
  provider: string;
  is_synthetic: boolean;
  promise_id: number | null;
  detail: string | null;
  created_at: string | null;
}

export interface VoiceSampleTarget {
  transaction_id: number;
  order_id: string;
  amount_paise: number;
  payment_method: string | null;
  customer_name: string;
  failure_category: string | null;
}

export interface VoiceSummary {
  is_simulated: boolean;
  provider: string;
  disclaimer: string;
  languages: string[];
  outcomes: string[];
  max_attempts_per_order: number;
  call_window_ist: string;
  outcome_counts: Record<string, number>;
  total_calls: number;
  promises_captured: number;
  opted_out_count: number;
  recent_calls: VoiceCallRecord[];
  sample_targets: VoiceSampleTarget[];
}

export interface VoiceScriptResponse {
  transaction_id: number;
  order_id: string;
  language: string;
  script: string;
  is_simulated: boolean;
  label: string;
  guardrails: {
    compliant: boolean;
    required_disclosure_present: boolean;
    opt_out_present: boolean;
    prohibited_terms_found: string[];
    issues: string[];
    language: string;
  };
}

export interface SimulatedCallResponse {
  status: "simulated" | "blocked";
  block_reason: string | null;
  rule_codes: string[];
  reasons: string[];
  attempted_outcome: string;
  language: string;
  script: string;
  guardrails: VoiceScriptResponse["guardrails"];
  is_simulated: boolean;
  promise: { id: number; order_id: string; status: string; due_date: string; amount_paise: number } | null;
  call: VoiceCallRecord | null;
}

export interface ScenariosSummary {
  scenario_counts: Array<{ scenario: string; label: string; count: number; amount_paise: number }>;
  checkout_abandonment?: {
    total_dropped: number;
    treated_count: number;
    holdout_count: number;
    treated_recovered_count: number;
    holdout_recovered_count: number;
    treated_recovered_paise: number;
    at_risk_paise: number;
    treated_recovery_rate_pct: number;
    holdout_recovery_rate_pct: number;
    delay_minutes: number;
    is_simulated: boolean;
    stages: Array<{ stage: string; count: number }>;
    recent_sessions: Array<{
      id: number;
      session_id: string;
      order_id: string;
      transaction_id: number | null;
      payment_method: string | null;
      drop_stage: string | null;
      amount_paise: number;
      intent_score: number | null;
      drop_reason_category: string | null;
      fallback_method: string | null;
      holdout_group: boolean;
      recovery_status: string;
      channel: string;
      language: string;
      block_reason: string | null;
      is_synthetic: boolean;
      created_at: string | null;
    }>;
  };
  payment_degradation: {
    methods: Array<{
      method: string;
      total: number;
      succeeded: number;
      failed: number;
      success_rate_percent: number;
    }>;
    root_cause: string;
    chosen_action: string;
  };
  mandate_sequencer: {
    schedule: Array<{ step: number; window: string; action: string; stop_rule: string }>;
    recent_cases: Array<{
      transaction_id: number;
      order_id: string;
      amount_paise: number;
      status: string;
      failure_code: string | null;
    }>;
  };
  b2b_receivables: {
    ladder: string[];
    invoices: Array<{
      transaction_id: number;
      order_id: string;
      amount_paise: number;
      status: string;
      current_rung: string;
    }>;
  };
  promises_to_pay: Array<{
    id: number;
    order_id: string;
    transaction_id: number | null;
    customer_name: string;
    amount_paise: number;
    due_date: string | null;
    status: "pending" | "kept" | "broken";
    next_follow_up_at: string | null;
    note: string | null;
  }>;
  voice_recovery?: VoiceSummary;
  roadmap: Array<{ key: string; title: string; status: string; description: string }>;
}

export interface AuditQuery {
  page: number;
  page_size: number;
  transaction_id?: number;
  event_type?: string;
  actor_type?: string;
  policy_result?: string;
}

// ----------------------------- Analytics -----------------------------

export interface FailureCategoryBreakdown {
  category: string;
  attempts: number;
  amount_paise: number;
}

export interface AtRiskCategoryBreakdown {
  category: string;
  orders: number;
  amount_paise: number;
}

export interface MlModelMetrics {
  display_name: string | null;
  cv: Record<string, number | null>;
  test: Record<string, number | null>;
}

export interface MlEvaluation {
  available: boolean;
  message?: string;
  model_version?: string;
  model_name?: string;
  display_name?: string;
  training_date?: string;
  dataset_version?: string;
  dataset_rows?: number;
  dataset_positive_rate?: number;
  dataset_source?: string;
  synthetic_data?: boolean;
  target?: { name: string; definition: string; observation_window_days: number };
  split?: {
    method: string;
    train_rows: number;
    test_rows: number;
    test_fraction: number;
  };
  risk_thresholds?: { low: number; medium: number; high?: number };
  selected_model?: string;
  selected_cv_metrics?: Record<string, number | null>;
  selected_test_metrics?: Record<string, number | null>;
  models?: Record<string, MlModelMetrics>;
  notes?: string[];
}

export interface AnalyticsOverview extends DashboardOverview {
  failure_category_breakdown: FailureCategoryBreakdown[];
  at_risk_by_failure_category: AtRiskCategoryBreakdown[];
  recovery_summary: RecoverySummary;
  ml_evaluation: MlEvaluation;
}

// ----------------------------- Settings -----------------------------

export interface SettingsResponse {
  ai: {
    provider: string;
    configured: boolean;
    model_configured: boolean;
    model_name: string | null;
    availability: string;
    last_success_at: string | null;
    last_error_at: string | null;
    last_error_type: string | null;
    consecutive_failures: number;
    fallback: string;
  };
  payments: {
    provider: string;
    mode: string;
    configured: boolean;
    webhook_configured: boolean;
    test_mode: boolean;
    key_mode: string;
    live_keys_blocked: boolean;
    payment_links_supported: boolean;
  };
  recovery_policy: {
    observation_window_days: number;
    require_approval: boolean;
    max_retry_recommendations: number;
    max_reminders_per_order: number;
    max_attempts_per_transaction?: number;
    max_contacts_per_customer_24h?: number;
    max_contacts_per_customer_30d?: number;
    daily_contact_cap?: number;
    daily_budget_cap_paise?: number;
    batch_contact_cap?: number;
    batch_budget_cap_paise?: number;
    auto_action_amount_limit_paise?: number;
    enforce_quiet_hours?: boolean;
    quiet_hours_ist?: string;
    checkout_recovery_delay_minutes?: number;
    degradation_enabled?: boolean;
    voice_max_attempts_per_order?: number;
  };
  notifications: {
    provider: string;
    simulated: boolean;
    channel: string;
    detail: string;
  };
  agent: {
    paused: boolean;
    status: string;
    updated_at: string;
  };
  security: {
    authentication_enabled: boolean;
    roles?: string[];
    operator_can?: string[];
    admin_only?: string[];
    secrets_exposed: boolean;
    note: string;
  };
  current_actor?: { actor_id: string; role: string };
  policy_overrides?: Array<{ key: string; value: unknown; updated_by: string; updated_at: string | null }>;
  generated_at: string;
}

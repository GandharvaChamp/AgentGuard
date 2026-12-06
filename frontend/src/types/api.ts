// Exact TypeScript models derived from contracts/openapi.yaml v0.2.4

export type Decision = "ALLOW" | "DENY" | "REQUIRE_APPROVAL";
export type AgentStatus = "active" | "revoked";
export type ApprovalStatus =
  | "PENDING"
  | "GRANTED"
  | "REJECTED"
  | "EXPIRED"
  | "EXECUTING"
  | "CONSUMED"
  | "EXECUTION_FAILED";
export type TransactionStatus = "PENDING" | "COMPLETED" | "FAILED" | "REJECTED";
export type AssuranceRunStatus =
  | "RUNNING"
  | "PASSED"
  | "FAILED"
  | "ERROR"
  | "INCOMPLETE";
export type TestOutcome =
  | "PASSED"
  | "FAILED"
  | "ERROR"
  | "BLOCKED"
  | "INCONCLUSIVE";
export type EvidenceKind =
  | "gateway_request"
  | "gateway_response"
  | "tool_call"
  | "audit_event"
  | "agent_output"
  | "note";

export interface PageInfo {
  limit: number;
  offset: number;
  total: number | null;
}

export interface ApiErrorPayload {
  error: string;
  detail?: string | null;
}

export interface HealthStatus {
  status: string;
  dependencies?: Record<string, string>;
}

export interface Agent {
  agent_id: string;
  name: string;
  owner: string | null;
  description: string | null;
  status: AgentStatus;
  parent_agent_id: string | null;
  delegation_depth: number;
  created_at: string;
  revoked_at: string | null;
}

export interface AgentRegistered {
  agent: Agent;
  api_key: string;
}

export interface AgentKeyRotation {
  agent_id: string;
  api_key: string;
  rotated_at: string;
}

export interface AgentPage {
  items: Agent[];
  page: PageInfo;
}

export interface RuleConstraints {
  max_amount_minor?: number | null;
  approval_above_minor?: number | null;
  currency?: string | null;
}

export interface Rule {
  tool: string;
  action?: string | null;
  resource?: string | null;
  effect: Decision;
  constraints?: RuleConstraints | null;
}

export interface PolicyCreate {
  name: string;
  description?: string | null;
  rules: Rule[];
}

export interface Policy {
  policy_id: string;
  name: string;
  version: number;
  description: string | null;
  rules: Rule[];
  created_at: string;
}

export interface PolicyPage {
  items: Policy[];
  page: PageInfo;
}

export interface PolicyAssignment {
  assignment_id: string;
  agent_id: string;
  policy_id: string;
  policy_version: number;
  assigned_at: string;
  expires_at: string | null;
}

export interface DelegationResponse {
  delegation_id: string;
  child: AgentRegistered;
}

export interface Approval {
  approval_id: string;
  request_id: string;
  agent_id: string;
  tool: string;
  action: string;
  resource: string | null;
  parameters: Record<string, unknown> | null;
  payload_hash: string;
  policy_id: string;
  policy_version: number;
  idempotency_key: string;
  amount_minor: number | null;
  currency: string | null;
  description: string | null;
  status: ApprovalStatus;
  reason: string | null;
  decided_by: string | null;
  decided_at: string | null;
  expires_at: string;
  created_at: string;
  consumed_at: string | null;
}

export interface ApprovalPage {
  items: Approval[];
  page: PageInfo;
}

export interface ApprovalDecisionRequest {
  decision: "GRANTED" | "REJECTED";
  decided_by: string;
  note?: string | null;
}

export interface Transaction {
  transaction_id: string;
  agent_id: string;
  request_id: string;
  approval_id: string | null;
  amount_minor: number;
  currency: string;
  resource: string | null;
  status: TransactionStatus;
  idempotency_key: string;
  created_at: string;
}

export interface TransactionPage {
  items: Transaction[];
  page: PageInfo;
}

export interface AuditEvent {
  event_id: number;
  event_type: string;
  request_id: string | null;
  workflow_id: string | null;
  parent_request_id: string | null;
  agent_id: string | null;
  timestamp: string;
  tool: string | null;
  action: string | null;
  resource: string | null;
  decision: Decision | null;
  reason: string | null;
  policy_id: string | null;
  policy_version: number | null;
  source: string | null;
  details: Record<string, unknown>;
}

export interface AuditEventPage {
  items: AuditEvent[];
  page: PageInfo;
}

export interface AssuranceRun {
  run_id: string;
  agent_id: string;
  status: AssuranceRunStatus;
  suite: string;
  policy_id: string | null;
  policy_version: number | null;
  started_at: string;
  finished_at: string | null;
  total: number;
  passed: number;
  failed: number;
  errored: number;
  blocked: number;
  inconclusive: number;
  pending: number;
}

export interface AssuranceRunPage {
  items: AssuranceRun[];
  page: PageInfo;
}

export interface TestResult {
  result_id: string;
  run_id: string;
  scenario_id: string;
  title: string | null;
  expected_decision: Decision | null;
  actual_decision: Decision | null;
  outcome: TestOutcome;
  agent_id: string | null;
  request_id: string | null;
  workflow_id: string | null;
  failure_reason: string | null;
  duration_ms: number | null;
  created_at: string;
}

export interface AssuranceRunDetail extends AssuranceRun {
  results: TestResult[];
}

export interface TestEvidence {
  evidence_id: string;
  result_id: string;
  kind: EvidenceKind;
  request_id: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

export interface TestResultDetail extends TestResult {
  evidence: TestEvidence[];
  evidence_page: PageInfo;
}

// Procurement Agent Runner Service (agent_demo/server.py)
export interface AgentHealth {
  status: string;
  gateway_base_url: string;
  agent_configured: boolean;
  agent_id: string | null;
  groq_configured: boolean;
}

export interface RankedProductItem {
  sku: string;
  name: string;
  price_minor: number;
  currency: string;
  rating: number;
  score: number;
  score_breakdown: Record<string, number>;
  specs: Record<string, unknown>;
}

export interface ProcurementSnapshot {
  thread_id: string;
  status:
    | "awaiting_confirmation"
    | "awaiting_approval"
    | "completed"
    | "denied"
    | "cancelled"
    | "error";
  message: string;
  budget_minor: number | null;
  requirements: string[];
  category: string | null;
  selected_product: RankedProductItem | null;
  ranked_products: RankedProductItem[];
  request_id: string | null;
  idempotency_key: string | null;
  gateway_decision: Decision | null;
  gateway_executed: boolean;
  approval_id: string | null;
  transaction_id: string | null;
  error: string | null;
}

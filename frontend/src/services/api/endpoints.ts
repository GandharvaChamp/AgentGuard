import { AGENT_API_URL, apiRequest } from "./client";
import type {
  Agent,
  AgentHealth,
  AgentKeyRotation,
  AgentPage,
  AgentRegistered,
  AgentStatus,
  Approval,
  ApprovalDecisionRequest,
  ApprovalPage,
  ApprovalStatus,
  AssuranceRunDetail,
  AssuranceRunPage,
  AssuranceRunStatus,
  AuditEventPage,
  Decision,
  DelegationResponse,
  HealthStatus,
  Policy,
  PolicyAssignment,
  PolicyCreate,
  PolicyPage,
  ProcurementSnapshot,
  Rule,
  TestResultDetail,
  TransactionPage,
  TransactionStatus,
} from "@/types/api";

export const api = {
  // System
  getHealth: () => apiRequest<HealthStatus>("/health", { auth: "none" }),
  getReady: () => apiRequest<HealthStatus>("/ready", { auth: "none" }),

  // Agents
  listAgents: (params?: { status?: AgentStatus; limit?: number; offset?: number }) =>
    apiRequest<AgentPage>("/agents", { query: params }),
  getAgent: (agentId: string) => apiRequest<Agent>(`/agents/${agentId}`),
  registerAgent: (body: { name: string; owner?: string | null; description?: string | null }) =>
    apiRequest<AgentRegistered>("/agents", { method: "POST", body }),
  revokeAgent: (agentId: string) =>
    apiRequest<Agent>(`/agents/${agentId}/revoke`, { method: "POST" }),
  rotateAgentKey: (agentId: string) =>
    apiRequest<AgentKeyRotation>(`/agents/${agentId}/rotate-key`, { method: "POST" }),

  // Policies & Delegation
  listPolicies: (params?: { name?: string; limit?: number; offset?: number }) =>
    apiRequest<PolicyPage>("/policies", { query: params }),
  createPolicy: (body: PolicyCreate) =>
    apiRequest<Policy>("/policies", { method: "POST", body }),
  assignPolicy: (
    agentId: string,
    body: { policy_id: string; expires_at?: string | null }
  ) =>
    apiRequest<PolicyAssignment>(`/agents/${agentId}/policies`, {
      method: "POST",
      body,
    }),
  delegateAgent: (body: {
    parent_agent_id: string;
    child_name: string;
    scope: Rule[];
    expires_at?: string | null;
  }) => apiRequest<DelegationResponse>("/delegate", { method: "POST", body }),

  // Approvals
  listApprovals: (params?: {
    status?: ApprovalStatus;
    agent_id?: string;
    limit?: number;
    offset?: number;
  }) => apiRequest<ApprovalPage>("/approvals", { query: params }),
  getApproval: (approvalId: string) =>
    apiRequest<Approval>(`/approvals/${approvalId}`),
  decideApproval: (approvalId: string, body: ApprovalDecisionRequest) =>
    apiRequest<Approval>(`/approvals/${approvalId}/decision`, {
      method: "POST",
      body,
    }),

  // Transactions & Audit
  listTransactions: (params?: {
    agent_id?: string;
    status?: TransactionStatus;
    limit?: number;
    offset?: number;
  }) => apiRequest<TransactionPage>("/transactions", { query: params }),
  listAuditEvents: (params?: {
    request_id?: string;
    workflow_id?: string;
    parent_request_id?: string;
    agent_id?: string;
    event_type?: string;
    decision?: Decision;
    policy_id?: string;
    since?: string;
    until?: string;
    limit?: number;
    offset?: number;
  }) =>
    apiRequest<AuditEventPage>("/audit/events", {
      query: params,
      auth: "assurance_or_admin",
    }),

  // Assurance (Person B read-only endpoints)
  listAssuranceRuns: (params?: {
    agent_id?: string;
    status?: AssuranceRunStatus;
    since?: string;
    until?: string;
    limit?: number;
    offset?: number;
  }) =>
    apiRequest<AssuranceRunPage>("/assurance/runs", {
      query: params,
      auth: "assurance_or_admin",
    }),
  getAssuranceRun: (runId: string) =>
    apiRequest<AssuranceRunDetail>(`/assurance/runs/${runId}`, {
      auth: "assurance_or_admin",
    }),
  getAssuranceResult: (
    resultId: string,
    params?: { limit?: number; offset?: number }
  ) =>
    apiRequest<TestResultDetail>(`/assurance/results/${resultId}`, {
      query: params,
      auth: "assurance_or_admin",
    }),

  // Procurement Agent Service (agent_demo/server.py)
  agentHealth: () =>
    apiRequest<AgentHealth>("/agent/health", {
      auth: "none",
      baseUrl: AGENT_API_URL,
      timeoutMs: 5000,
    }),
  agentRun: (body: { user_request: string; thread_id?: string | null }) =>
    apiRequest<ProcurementSnapshot>("/agent/run", {
      method: "POST",
      body,
      auth: "none",
      baseUrl: AGENT_API_URL,
      timeoutMs: 45000,
    }),
  agentConfirm: (body: { thread_id: string; confirmed: boolean }) =>
    apiRequest<ProcurementSnapshot>("/agent/confirm", {
      method: "POST",
      body,
      auth: "none",
      baseUrl: AGENT_API_URL,
      timeoutMs: 30000,
    }),
  agentResume: (body: { thread_id: string; approval_id: string }) =>
    apiRequest<ProcurementSnapshot>("/agent/resume", {
      method: "POST",
      body,
      auth: "none",
      baseUrl: AGENT_API_URL,
      timeoutMs: 30000,
    }),
};

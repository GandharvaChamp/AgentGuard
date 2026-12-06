import React, { useCallback, useEffect, useState } from "react";
import { KeyRound, Plus, RefreshCw, ShieldAlert, ShieldPlus } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { ApiClientError } from "@/services/api/client";
import type { Agent, AgentStatus, Policy } from "@/types/api";
import {
  AlertBanner,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  Select,
  statusTone,
} from "@/components/common/ui";
import { formatTimestamp } from "@/utils/format";

export function AgentsPage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [statusFilter, setStatusFilter] = useState<"" | AgentStatus>("");
  const [selectedAgent, setSelectedAgent] = useState<Agent | null>(null);

  // Registration modal
  const [regOpen, setRegOpen] = useState(false);
  const [regName, setRegName] = useState("");
  const [regOwner, setRegOwner] = useState("");
  const [regDesc, setRegDesc] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // One-time secret reveal modal (never persisted)
  const [secretModal, setSecretModal] = useState<{
    title: string;
    agentId: string;
    apiKey: string;
  } | null>(null);

  // Assign policy modal
  const [assignAgentId, setAssignAgentId] = useState<string | null>(null);
  const [assignPolicyId, setAssignPolicyId] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [agRes, polRes] = await Promise.all([
        api.listAgents({
          status: statusFilter || undefined,
          limit: 100,
        }),
        api.listPolicies({ limit: 100 }),
      ]);
      setAgents(agRes.items);
      setPolicies(polRes.items);
      if (polRes.items.length > 0 && !assignPolicyId) {
        setAssignPolicyId(polRes.items[0].policy_id);
      }
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load agents."
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter, assignPolicyId]);

  useEffect(() => {
    void load();
    const h = () => void load();
    window.addEventListener("agentguard-auth-changed", h);
    return () => window.removeEventListener("agentguard-auth-changed", h);
  }, [load]);

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.registerAgent({
        name: regName.trim(),
        owner: regOwner.trim() || null,
        description: regDesc.trim() || null,
      });
      setRegOpen(false);
      setRegName("");
      setRegOwner("");
      setRegDesc("");
      setSecretModal({
        title: "Agent Registered — Save API Key Now",
        agentId: res.agent.agent_id,
        apiKey: res.api_key,
      });
      await load();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to register agent."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleRevoke = async (agentId: string) => {
    if (
      !window.confirm(
        `Revoke agent ${agentId}? All active tokens and delegated children will be revoked immediately.`
      )
    ) {
      return;
    }
    setError(null);
    try {
      await api.revokeAgent(agentId);
      setNotice(`Agent ${agentId} revoked.`);
      setSelectedAgent(null);
      await load();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to revoke agent."
      );
    }
  };

  const handleRotateKey = async (agentId: string) => {
    if (
      !window.confirm(
        `Rotate API key for ${agentId}? Previous keys and tokens will stop working immediately.`
      )
    ) {
      return;
    }
    setError(null);
    try {
      const res = await api.rotateAgentKey(agentId);
      setSecretModal({
        title: "API Key Rotated — Save New Key Now",
        agentId: res.agent_id,
        apiKey: res.api_key,
      });
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to rotate key."
      );
    }
  };

  const handleAssignPolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignAgentId || !assignPolicyId) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.assignPolicy(assignAgentId, {
        policy_id: assignPolicyId,
      });
      setNotice(
        `Assigned policy ${res.policy_id} (v${res.policy_version}) to ${res.agent_id}.`
      );
      setAssignAgentId(null);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to assign policy."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-100">
            Agent Management
          </h1>
          <p className="text-xs text-muted">
            Register agents, manage credentials, assign policies, and revoke compromised identities.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as "" | AgentStatus)}
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="revoked">Revoked</option>
          </Select>
          <Button variant="secondary" size="sm" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
          <Button size="sm" onClick={() => setRegOpen(true)}>
            <Plus className="h-3.5 w-3.5" />
            Register Agent
          </Button>
        </div>
      </div>

      {error && <AlertBanner tone="danger" message={error} onDismiss={() => setError(null)} />}
      {notice && (
        <AlertBanner tone="success" message={notice} onDismiss={() => setNotice(null)} />
      )}

      <Card>
        <CardHeader
          title="Registered Agents"
          subtitle={`${agents.length} agent(s) loaded`}
        />
        {loading ? (
          <LoadingState label="Loading agents…" />
        ) : agents.length === 0 ? (
          <EmptyState
            title="No agents found"
            description="Register an AI agent to issue credentials and enforce runtime policies."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                <tr>
                  <th className="px-4 py-2.5">Name / ID</th>
                  <th className="px-4 py-2.5">Owner</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Delegation Depth</th>
                  <th className="px-4 py-2.5">Created</th>
                  <th className="px-4 py-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {agents.map((ag) => (
                  <tr key={ag.agent_id} className="hover:bg-panel/40">
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => setSelectedAgent(ag)}
                        className="text-left hover:text-sky-300"
                      >
                        <p className="font-medium text-slate-100">{ag.name}</p>
                        <p className="font-mono text-[11px] text-muted">
                          {ag.agent_id}
                        </p>
                      </button>
                    </td>
                    <td className="px-4 py-3 text-slate-300">
                      {ag.owner || "—"}
                    </td>
                    <td className="px-4 py-3">
                      <Badge tone={statusTone(ag.status)}>{ag.status}</Badge>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {ag.delegation_depth}
                      {ag.parent_agent_id && (
                        <span className="ml-1.5 text-[11px] text-muted">
                          (parent: {ag.parent_agent_id})
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-muted">
                      {formatTimestamp(ag.created_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={ag.status !== "active" || policies.length === 0}
                          onClick={() => setAssignAgentId(ag.agent_id)}
                          title="Assign Policy"
                        >
                          <ShieldPlus className="h-3.5 w-3.5" />
                          Policy
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={ag.status !== "active"}
                          onClick={() => void handleRotateKey(ag.agent_id)}
                          title="Rotate Key"
                        >
                          <KeyRound className="h-3.5 w-3.5" />
                          Rotate
                        </Button>
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={ag.status !== "active"}
                          onClick={() => void handleRevoke(ag.agent_id)}
                        >
                          <ShieldAlert className="h-3.5 w-3.5" />
                          Revoke
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Agent Detail Modal */}
      <Modal
        open={Boolean(selectedAgent)}
        onClose={() => setSelectedAgent(null)}
        title={selectedAgent ? `Agent: ${selectedAgent.name}` : "Agent Detail"}
      >
        {selectedAgent && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-3 rounded bg-panel p-3">
              <div>
                <p className="text-muted">Agent ID</p>
                <p className="font-mono text-slate-100">{selectedAgent.agent_id}</p>
              </div>
              <div>
                <p className="text-muted">Status</p>
                <Badge tone={statusTone(selectedAgent.status)}>
                  {selectedAgent.status}
                </Badge>
              </div>
              <div>
                <p className="text-muted">Owner</p>
                <p className="text-slate-200">{selectedAgent.owner || "—"}</p>
              </div>
              <div>
                <p className="text-muted">Delegation Depth</p>
                <p className="font-mono text-slate-200">
                  {selectedAgent.delegation_depth}
                </p>
              </div>
              <div>
                <p className="text-muted">Created At</p>
                <p className="text-slate-200">
                  {formatTimestamp(selectedAgent.created_at)}
                </p>
              </div>
              <div>
                <p className="text-muted">Revoked At</p>
                <p className="text-slate-200">
                  {formatTimestamp(selectedAgent.revoked_at)}
                </p>
              </div>
            </div>
            <div>
              <p className="text-muted">Description</p>
              <p className="mt-1 text-slate-200">
                {selectedAgent.description || "No description provided."}
              </p>
            </div>
          </div>
        )}
      </Modal>

      {/* Register Modal */}
      <Modal
        open={regOpen}
        onClose={() => setRegOpen(false)}
        title="Register New Agent"
      >
        <form onSubmit={(e) => void handleRegister(e)} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Agent Name *
            </label>
            <Input
              required
              value={regName}
              onChange={(e) => setRegName(e.target.value)}
              placeholder="e.g. procurement-agent"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Owner
            </label>
            <Input
              value={regOwner}
              onChange={(e) => setRegOwner(e.target.value)}
              placeholder="e.g. platform-team"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Description
            </label>
            <Input
              value={regDesc}
              onChange={(e) => setRegDesc(e.target.value)}
              placeholder="Optional purpose"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" size="sm" onClick={() => setRegOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={submitting}>
              {submitting ? "Registering…" : "Register"}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Assign Policy Modal */}
      <Modal
        open={Boolean(assignAgentId)}
        onClose={() => setAssignAgentId(null)}
        title={`Assign Policy to ${assignAgentId || ""}`}
      >
        <form onSubmit={(e) => void handleAssignPolicy(e)} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Select Policy
            </label>
            <Select
              className="w-full"
              value={assignPolicyId}
              onChange={(e) => setAssignPolicyId(e.target.value)}
            >
              {policies.map((p) => (
                <option key={p.policy_id} value={p.policy_id}>
                  {p.name} (v{p.version}) — {p.policy_id}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => setAssignAgentId(null)}
            >
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={submitting}>
              Assign Policy
            </Button>
          </div>
        </form>
      </Modal>

      {/* One-time Secret Modal */}
      <Modal
        open={Boolean(secretModal)}
        onClose={() => setSecretModal(null)}
        title={secretModal?.title || "API Key"}
      >
        {secretModal && (
          <div className="space-y-4 text-xs">
            <AlertBanner
              tone="warning"
              title="One-time credential display"
              message="Copy this API key now. It is hashed on the backend and cannot be retrieved again."
            />
            <div className="space-y-2 rounded bg-panel p-3 font-mono">
              <p className="text-muted">
                Agent ID: <span className="text-slate-100">{secretModal.agentId}</span>
              </p>
              <p className="break-all text-emerald-300">{secretModal.apiKey}</p>
            </div>
            <div className="flex justify-end gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void navigator.clipboard.writeText(secretModal.apiKey)}
              >
                Copy Key
              </Button>
              <Button size="sm" onClick={() => setSecretModal(null)}>
                Done
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

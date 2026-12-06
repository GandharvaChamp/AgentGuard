import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Check, Play, RefreshCw, ShieldCheck, X } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { AGENT_API_URL, ApiClientError } from "@/services/api/client";
import type { AgentHealth, ProcurementSnapshot } from "@/types/api";
import {
  AlertBanner,
  Badge,
  Button,
  Card,
  CardHeader,
  Input,
  LoadingState,
  statusTone,
} from "@/components/common/ui";
import { formatInrMinor } from "@/utils/format";

export function ProcurementAgentPage() {
  const [health, setHealth] = useState<AgentHealth | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [prompt, setPrompt] = useState(
    "I need a laptop under ₹70,000 with 16GB RAM and SSD"
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<ProcurementSnapshot | null>(null);

  const checkAgentService = async () => {
    setHealthError(null);
    try {
      const h = await api.agentHealth();
      setHealth(h);
    } catch {
      setHealth(null);
      setHealthError(
        `Procurement Agent service is offline at ${AGENT_API_URL}. Start it with: uvicorn agent_demo.server:app --port 8001`
      );
    }
  };

  useEffect(() => {
    void checkAgentService();
  }, []);

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.agentRun({ user_request: prompt.trim() });
      setSnapshot(res);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to run Procurement Agent."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async (confirmed: boolean) => {
    if (!snapshot) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.agentConfirm({
        thread_id: snapshot.thread_id,
        confirmed,
      });
      setSnapshot(res);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to confirm purchase."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleResume = async () => {
    if (!snapshot || !snapshot.approval_id) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.agentResume({
        thread_id: snapshot.thread_id,
        approval_id: snapshot.approval_id,
      });
      setSnapshot(res);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to resume after approval."
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-100">
            Procurement Agent
          </h1>
          <p className="text-xs text-muted">
            LangGraph workflow backed by the Python SDK and enforced by /gateway/execute.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void checkAgentService()}>
          <RefreshCw className="h-3.5 w-3.5" />
          Check Agent Service
        </Button>
      </div>

      {healthError && (
        <AlertBanner
          tone="warning"
          title="Agent Service Offline"
          message={healthError}
        />
      )}

      {health && (!health.agent_configured || !health.groq_configured) && (
        <AlertBanner
          tone="warning"
          title="Agent Configuration Incomplete"
          message={`agent_configured=${String(
            health.agent_configured
          )}, groq_configured=${String(
            health.groq_configured
          )}. Configure AGENTGUARD_AGENT_ID, AGENTGUARD_API_KEY, and GROQ_API_KEY in .env.`}
        />
      )}

      {error && <AlertBanner tone="danger" message={error} onDismiss={() => setError(null)} />}

      {/* Step 1: Requirement Input */}
      <Card>
        <CardHeader
          title="1. Purchasing Requirement"
          subtitle="Groq extracts budget and keywords; deterministic Python ranks the catalogue."
          action={
            health && (
              <Badge tone="info">
                Agent: {health.agent_id || "unconfigured"}
              </Badge>
            )
          }
        />
        <form onSubmit={(e) => void handleRun(e)} className="flex flex-wrap gap-3 p-5">
          <Input
            className="min-w-[260px] flex-1"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Describe what you want to buy and your budget in INR…"
          />
          <Button type="submit" disabled={busy || !health}>
            <Play className="h-3.5 w-3.5" />
            {busy ? "Running…" : "Search & Recommend"}
          </Button>
        </form>
      </Card>

      {busy && <LoadingState label="Executing LangGraph workflow…" />}

      {/* Step 2 & 3: Workflow State */}
      {snapshot && !busy && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader
              title="2. Recommendation & Confirmation"
              subtitle={`Thread: ${snapshot.thread_id}`}
              action={<Badge tone={statusTone(snapshot.gateway_decision || snapshot.status)}>{snapshot.gateway_decision || snapshot.status}</Badge>}
            />
            <div className="space-y-4 p-5 text-xs">
              <div className="grid grid-cols-2 gap-3 rounded bg-panel p-3">
                <div>
                  <p className="text-muted">Extracted Budget</p>
                  <p className="font-mono text-slate-100">
                    {formatInrMinor(snapshot.budget_minor, "INR")}
                  </p>
                </div>
                <div>
                  <p className="text-muted">Category</p>
                  <p className="font-mono text-slate-100">
                    {snapshot.category || "any"}
                  </p>
                </div>
              </div>

              {snapshot.selected_product && (
                <div className="rounded border border-border bg-background p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold text-slate-100">
                        {snapshot.selected_product.name}
                      </p>
                      <p className="font-mono text-[11px] text-muted">
                        SKU: {snapshot.selected_product.sku} · Rating{" "}
                        {snapshot.selected_product.rating}/5.0 · Score{" "}
                        {snapshot.selected_product.score.toFixed(3)}
                      </p>
                    </div>
                    <p className="font-mono text-sm font-semibold text-sky-300">
                      {formatInrMinor(
                        snapshot.selected_product.price_minor,
                        snapshot.selected_product.currency
                      )}
                    </p>
                  </div>
                </div>
              )}

              <pre className="whitespace-pre-wrap rounded bg-panel p-3 font-sans text-xs text-slate-200">
                {snapshot.message}
              </pre>

              {snapshot.status === "awaiting_confirmation" && (
                <div className="flex gap-2">
                  <Button
                    disabled={busy}
                    onClick={() => void handleConfirm(true)}
                  >
                    <Check className="h-3.5 w-3.5" />
                    Confirm Purchase & Execute via Gateway
                  </Button>
                  <Button
                    variant="danger"
                    disabled={busy}
                    onClick={() => void handleConfirm(false)}
                  >
                    <X className="h-3.5 w-3.5" />
                    Cancel Purchase
                  </Button>
                </div>
              )}

              {snapshot.status === "awaiting_approval" && snapshot.approval_id && (
                <div className="space-y-3 rounded border border-amber-500/30 bg-amber-500/10 p-3">
                  <p className="text-amber-200">
                    Gateway returned <strong>REQUIRE_APPROVAL</strong> (ID:{" "}
                    <code className="font-mono">{snapshot.approval_id}</code>).
                    Approve it on the{" "}
                    <Link to="/approvals" className="underline">
                      Human Approvals
                    </Link>{" "}
                    page, then click Resume below.
                  </p>
                  <Button disabled={busy} onClick={() => void handleResume()}>
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Verify Grant & Resume Payment
                  </Button>
                </div>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="3. Gateway & Idempotency Telemetry"
              subtitle="Authoritative fields returned by /gateway/execute"
            />
            <div className="space-y-3 p-5 text-xs">
              <div className="grid grid-cols-2 gap-3 rounded bg-panel p-3 font-mono">
                <div>
                  <p className="text-muted">Decision</p>
                  <p className="text-slate-100">
                    {snapshot.gateway_decision || "pending"}
                  </p>
                </div>
                <div>
                  <p className="text-muted">Executed</p>
                  <p className="text-slate-100">
                    {String(snapshot.gateway_executed)}
                  </p>
                </div>
                <div>
                  <p className="text-muted">Request ID</p>
                  <p className="truncate text-slate-200">
                    {snapshot.request_id || "—"}
                  </p>
                </div>
                <div>
                  <p className="text-muted">Idempotency Key</p>
                  <p className="truncate text-slate-200">
                    {snapshot.idempotency_key || "—"}
                  </p>
                </div>
                <div>
                  <p className="text-muted">Approval ID</p>
                  <p className="truncate text-amber-300">
                    {snapshot.approval_id || "—"}
                  </p>
                </div>
                <div>
                  <p className="text-muted">Transaction ID</p>
                  <p className="truncate text-emerald-300">
                    {snapshot.transaction_id || "—"}
                  </p>
                </div>
              </div>

              {snapshot.ranked_products.length > 0 && (
                <div>
                  <p className="mb-2 font-medium text-slate-300">
                    Deterministic Catalogue Ranking (Top {snapshot.ranked_products.length})
                  </p>
                  <div className="divide-y divide-border rounded border border-border">
                    {snapshot.ranked_products.map((rp) => (
                      <div
                        key={rp.sku}
                        className="flex items-center justify-between px-3 py-2"
                      >
                        <div>
                          <p className="text-slate-200">{rp.name}</p>
                          <p className="font-mono text-[11px] text-muted">
                            {rp.sku} · score {rp.score.toFixed(3)}
                          </p>
                        </div>
                        <span className="font-mono text-slate-200">
                          {formatInrMinor(rp.price_minor, rp.currency)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}

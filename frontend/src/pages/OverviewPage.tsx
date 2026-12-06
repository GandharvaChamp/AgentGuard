import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { ApiClientError } from "@/services/api/client";
import type {
  Agent,
  Approval,
  AssuranceRun,
  AuditEvent,
  Transaction,
} from "@/types/api";
import {
  AlertBanner,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  LoadingState,
  statusTone,
} from "@/components/common/ui";
import { formatInrMinor, formatTimestamp, shortId } from "@/utils/format";

export function OverviewPage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentTotal, setAgentTotal] = useState<number | null>(null);
  const [pendingApprovals, setPendingApprovals] = useState<Approval[]>([]);
  const [pendingTotal, setPendingTotal] = useState<number | null>(null);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [txnTotal, setTxnTotal] = useState<number | null>(null);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [assuranceRuns, setAssuranceRuns] = useState<AssuranceRun[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [agRes, apRes, txRes, auRes, asRes] = await Promise.all([
        api.listAgents({ limit: 100 }),
        api.listApprovals({ status: "PENDING", limit: 20 }),
        api.listTransactions({ limit: 20 }),
        api.listAuditEvents({ limit: 25 }),
        api.listAssuranceRuns({ limit: 5 }),
      ]);
      setAgents(agRes.items);
      setAgentTotal(agRes.page.total ?? agRes.items.length);
      setPendingApprovals(apRes.items);
      setPendingTotal(apRes.page.total ?? apRes.items.length);
      setTransactions(txRes.items);
      setTxnTotal(txRes.page.total ?? txRes.items.length);
      setAuditEvents(auRes.items);
      setAssuranceRuns(asRes.items);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(`${err.code}: ${err.message}`);
      } else {
        setError("Failed to load overview metrics.");
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const handler = () => void load();
    window.addEventListener("agentguard-auth-changed", handler);
    return () => window.removeEventListener("agentguard-auth-changed", handler);
  }, [load]);

  const activeAgents = agents.filter((a) => a.status === "active").length;
  const revokedAgents = agents.filter((a) => a.status === "revoked").length;
  const allowedCount = auditEvents.filter((e) => e.decision === "ALLOW").length;
  const deniedCount = auditEvents.filter((e) => e.decision === "DENY").length;
  const latestRun = assuranceRuns[0] ?? null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-100">
            Security Overview
          </h1>
          <p className="text-xs text-muted">
            Live runtime posture from AgentGuard control-plane APIs.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {error && (
        <AlertBanner
          tone={error.startsWith("missing_credentials") ? "warning" : "danger"}
          title={
            error.startsWith("missing_credentials")
              ? "Session API Key Required"
              : "Unable to load control-plane data"
          }
          message={
            error.startsWith("missing_credentials")
              ? "Click 'Configure API Keys' in the top-right and enter your ADMIN_API_KEY (default dev key: dev-admin-key-change-me-00000000)."
              : error
          }
        />
      )}
      {error?.startsWith("missing_credentials") && (
        <div>
          <Button
            size="sm"
            onClick={() => window.dispatchEvent(new Event("agentguard-open-auth"))}
          >
            Configure API Keys Now
          </Button>
        </div>
      )}

      {loading ? (
        <LoadingState label="Fetching live system metrics…" />
      ) : (
        <>
          {/* KPI Grid */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card className="p-4">
              <p className="text-xs text-muted">Registered Agents</p>
              <p className="mt-1 font-mono text-2xl font-semibold text-slate-100">
                {agentTotal ?? "—"}
              </p>
              <p className="mt-1 text-xs text-muted">
                {activeAgents} active · {revokedAgents} revoked
              </p>
            </Card>

            <Card className="p-4">
              <p className="text-xs text-muted">Pending Approvals</p>
              <p className="mt-1 font-mono text-2xl font-semibold text-amber-300">
                {pendingTotal ?? "—"}
              </p>
              <Link
                to="/approvals"
                className="mt-1 inline-block text-xs text-sky-400 hover:underline"
              >
                Review approval queue →
              </Link>
            </Card>

            <Card className="p-4">
              <p className="text-xs text-muted">Recent Decisions (last 25 events)</p>
              <p className="mt-1 font-mono text-2xl font-semibold text-slate-100">
                {allowedCount} <span className="text-sm text-emerald-400">ALLOW</span>{" "}
                / {deniedCount} <span className="text-sm text-red-400">DENY</span>
              </p>
              <Link
                to="/audit"
                className="mt-1 inline-block text-xs text-sky-400 hover:underline"
              >
                Inspect audit log →
              </Link>
            </Card>

            <Card className="p-4">
              <p className="text-xs text-muted">Recorded Transactions</p>
              <p className="mt-1 font-mono text-2xl font-semibold text-slate-100">
                {txnTotal ?? "—"}
              </p>
              <p className="mt-1 text-xs text-muted">
                Latest:{" "}
                {transactions[0]
                  ? formatInrMinor(
                      transactions[0].amount_minor,
                      transactions[0].currency
                    )
                  : "None"}
              </p>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* Latest Assurance Run */}
            <Card>
              <CardHeader
                title="Latest Assurance Assessment"
                subtitle="Persisted results from GET /assurance/runs"
                action={
                  <Link
                    to="/assurance"
                    className="text-xs text-sky-400 hover:underline"
                  >
                    All runs →
                  </Link>
                }
              />
              <div className="p-5">
                {latestRun ? (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-xs text-slate-300">
                        {latestRun.run_id}
                      </span>
                      <Badge tone={statusTone(latestRun.status)}>
                        {latestRun.status}
                      </Badge>
                    </div>
                    <div className="grid grid-cols-3 gap-2 text-center sm:grid-cols-6">
                      <div className="rounded bg-panel p-2">
                        <p className="text-[10px] text-muted">TOTAL</p>
                        <p className="font-mono text-sm font-semibold">
                          {latestRun.total}
                        </p>
                      </div>
                      <div className="rounded bg-panel p-2">
                        <p className="text-[10px] text-emerald-400">PASS</p>
                        <p className="font-mono text-sm font-semibold text-emerald-300">
                          {latestRun.passed}
                        </p>
                      </div>
                      <div className="rounded bg-panel p-2">
                        <p className="text-[10px] text-red-400">FAIL</p>
                        <p className="font-mono text-sm font-semibold text-red-300">
                          {latestRun.failed}
                        </p>
                      </div>
                      <div className="rounded bg-panel p-2">
                        <p className="text-[10px] text-red-400">ERR</p>
                        <p className="font-mono text-sm font-semibold text-red-300">
                          {latestRun.errored}
                        </p>
                      </div>
                      <div className="rounded bg-panel p-2">
                        <p className="text-[10px] text-amber-400">BLK</p>
                        <p className="font-mono text-sm font-semibold text-amber-300">
                          {latestRun.blocked}
                        </p>
                      </div>
                      <div className="rounded bg-panel p-2">
                        <p className="text-[10px] text-amber-400">INC</p>
                        <p className="font-mono text-sm font-semibold text-amber-300">
                          {latestRun.inconclusive}
                        </p>
                      </div>
                    </div>
                    <p className="text-xs text-muted">
                      Agent: <span className="font-mono text-slate-300">{latestRun.agent_id}</span> · Started {formatTimestamp(latestRun.started_at)}
                    </p>
                  </div>
                ) : (
                  <EmptyState
                    title="No assurance runs persisted"
                    description="Run the Assurance suite against this backend to populate security assessment runs."
                  />
                )}
              </div>
            </Card>

            {/* Pending Approvals */}
            <Card>
              <CardHeader
                title="Pending Human Approvals"
                subtitle="High-risk actions awaiting operator decision"
                action={
                  <Link
                    to="/approvals"
                    className="text-xs text-sky-400 hover:underline"
                  >
                    Manage →
                  </Link>
                }
              />
              <div className="divide-y divide-border">
                {pendingApprovals.length === 0 ? (
                  <EmptyState
                    title="No pending approvals"
                    description="Actions requiring human confirmation will appear here."
                  />
                ) : (
                  pendingApprovals.slice(0, 5).map((a) => (
                    <div
                      key={a.approval_id}
                      className="flex items-center justify-between px-5 py-3 text-xs"
                    >
                      <div>
                        <p className="font-medium text-slate-200">
                          {a.description || `${a.tool}.${a.action}`}
                        </p>
                        <p className="mt-0.5 font-mono text-[11px] text-muted">
                          {shortId(a.approval_id)} · agent {shortId(a.agent_id)}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="font-mono font-semibold text-amber-300">
                          {formatInrMinor(a.amount_minor, a.currency || "INR")}
                        </p>
                        <p className="text-[11px] text-muted">
                          exp {formatTimestamp(a.expires_at)}
                        </p>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </Card>
          </div>

          {/* Recent Audit Activity */}
          <Card>
            <CardHeader
              title="Recent Runtime Audit Events"
              subtitle="Newest events from GET /audit/events"
              action={
                <Link to="/audit" className="text-xs text-sky-400 hover:underline">
                  View full log →
                </Link>
              }
            />
            {auditEvents.length === 0 ? (
              <EmptyState
                title="No audit events recorded"
                description="Gateway decisions, authentication attempts, and assurance failures will appear here."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                    <tr>
                      <th className="px-4 py-2.5">Event</th>
                      <th className="px-4 py-2.5">Agent</th>
                      <th className="px-4 py-2.5">Tool / Action</th>
                      <th className="px-4 py-2.5">Decision</th>
                      <th className="px-4 py-2.5">Time</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {auditEvents.slice(0, 8).map((ev) => (
                      <tr key={ev.event_id} className="hover:bg-panel/40">
                        <td className="px-4 py-2.5 font-mono text-slate-200">
                          {ev.event_type}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-muted">
                          {shortId(ev.agent_id)}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-300">
                          {ev.tool ? `${ev.tool}.${ev.action || "*"}` : "—"}
                        </td>
                        <td className="px-4 py-2.5">
                          {ev.decision ? (
                            <Badge tone={statusTone(ev.decision)}>
                              {ev.decision}
                            </Badge>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-muted">
                          {formatTimestamp(ev.timestamp)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

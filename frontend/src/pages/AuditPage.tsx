import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Eye, RefreshCw } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { ApiClientError } from "@/services/api/client";
import type { AuditEvent, Decision, Transaction, TransactionStatus } from "@/types/api";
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
import { formatInrMinor, formatTimestamp, shortId } from "@/utils/format";

export function AuditPage() {
  const [tab, setTab] = useState<"audit" | "transactions">("audit");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Audit state
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [eventTotal, setEventTotal] = useState(0);
  const [decisionFilter, setDecisionFilter] = useState<"" | Decision>("");
  const [agentFilter, setAgentFilter] = useState("");
  const [requestFilter, setRequestFilter] = useState("");
  const [auditOffset, setAuditOffset] = useState(0);
  const [selectedEvent, setSelectedEvent] = useState<AuditEvent | null>(null);

  // Transactions state
  const [txns, setTxns] = useState<Transaction[]>([]);
  const [txnTotal, setTxnTotal] = useState(0);
  const [txnStatusFilter, setTxnStatusFilter] = useState<"" | TransactionStatus>("");
  const [txnOffset, setTxnOffset] = useState(0);

  const limit = 50;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      if (tab === "audit") {
        const res = await api.listAuditEvents({
          decision: decisionFilter || undefined,
          agent_id: agentFilter.trim() || undefined,
          request_id: requestFilter.trim() || undefined,
          limit,
          offset: auditOffset,
        });
        setEvents(res.items);
        setEventTotal(res.page.total ?? res.items.length);
      } else {
        const res = await api.listTransactions({
          status: txnStatusFilter || undefined,
          agent_id: agentFilter.trim() || undefined,
          limit,
          offset: txnOffset,
        });
        setTxns(res.items);
        setTxnTotal(res.page.total ?? res.items.length);
      }
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load records."
      );
    } finally {
      setLoading(false);
    }
  }, [tab, decisionFilter, agentFilter, requestFilter, auditOffset, txnStatusFilter, txnOffset]);

  useEffect(() => {
    void load();
    const h = () => void load();
    window.addEventListener("agentguard-auth-changed", h);
    return () => window.removeEventListener("agentguard-auth-changed", h);
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-100">
            Audit & Transactions
          </h1>
          <p className="text-xs text-muted">
            Tamper-evident runtime decisions, security test failures, and simulated INR payment records.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={tab === "audit" ? "primary" : "secondary"}
            size="sm"
            onClick={() => setTab("audit")}
          >
            Audit Events
          </Button>
          <Button
            variant={tab === "transactions" ? "primary" : "secondary"}
            size="sm"
            onClick={() => setTab("transactions")}
          >
            Transactions
          </Button>
          <Button variant="secondary" size="sm" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        </div>
      </div>

      {/* Filters */}
      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-3">
          <Input
            className="w-48"
            placeholder="Filter by agent_id…"
            value={agentFilter}
            onChange={(e) => {
              setAuditOffset(0);
              setTxnOffset(0);
              setAgentFilter(e.target.value);
            }}
          />
          {tab === "audit" ? (
            <>
              <Input
                className="w-52"
                placeholder="Filter by request_id…"
                value={requestFilter}
                onChange={(e) => {
                  setAuditOffset(0);
                  setRequestFilter(e.target.value);
                }}
              />
              <Select
                value={decisionFilter}
                onChange={(e) => {
                  setAuditOffset(0);
                  setDecisionFilter(e.target.value as "" | Decision);
                }}
              >
                <option value="">All decisions</option>
                <option value="ALLOW">ALLOW</option>
                <option value="DENY">DENY</option>
                <option value="REQUIRE_APPROVAL">REQUIRE_APPROVAL</option>
              </Select>
            </>
          ) : (
            <Select
              value={txnStatusFilter}
              onChange={(e) => {
                setTxnOffset(0);
                setTxnStatusFilter(e.target.value as "" | TransactionStatus);
              }}
            >
              <option value="">All transaction statuses</option>
              <option value="COMPLETED">COMPLETED</option>
              <option value="PENDING">PENDING</option>
              <option value="FAILED">FAILED</option>
              <option value="REJECTED">REJECTED</option>
            </Select>
          )}
        </div>
      </Card>

      {error && <AlertBanner tone="danger" message={error} onDismiss={() => setError(null)} />}

      {tab === "audit" ? (
        <Card>
          <CardHeader
            title="Runtime Audit Events"
            subtitle={`${eventTotal} event(s)`}
            action={
              <div className="flex items-center gap-2 text-xs">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={auditOffset === 0}
                  onClick={() => setAuditOffset((o) => Math.max(0, o - limit))}
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                </Button>
                <span className="font-mono text-muted">
                  {eventTotal === 0 ? 0 : auditOffset + 1}–
                  {Math.min(auditOffset + limit, eventTotal)} / {eventTotal}
                </span>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={auditOffset + limit >= eventTotal}
                  onClick={() => setAuditOffset((o) => o + limit)}
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </Button>
              </div>
            }
          />
          {loading ? (
            <LoadingState label="Loading audit events…" />
          ) : events.length === 0 ? (
            <EmptyState
              title="No audit events found"
              description="Adjust filters or execute actions through /gateway/execute."
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                  <tr>
                    <th className="px-4 py-2.5">ID</th>
                    <th className="px-4 py-2.5">Type</th>
                    <th className="px-4 py-2.5">Agent</th>
                    <th className="px-4 py-2.5">Tool / Action</th>
                    <th className="px-4 py-2.5">Decision</th>
                    <th className="px-4 py-2.5">Reason</th>
                    <th className="px-4 py-2.5">Timestamp</th>
                    <th className="px-4 py-2.5 text-right">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {events.map((ev) => (
                    <tr key={ev.event_id} className="hover:bg-panel/40">
                      <td className="px-4 py-2.5 font-mono text-muted">
                        #{ev.event_id}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-slate-100">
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
                      <td className="max-w-xs truncate px-4 py-2.5 text-slate-300">
                        {ev.reason || "—"}
                      </td>
                      <td className="px-4 py-2.5 text-muted">
                        {formatTimestamp(ev.timestamp)}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => setSelectedEvent(ev)}
                        >
                          <Eye className="h-3.5 w-3.5" />
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      ) : (
        <Card>
          <CardHeader
            title="Simulated Payment Transactions"
            subtitle={`${txnTotal} transaction(s)`}
          />
          {loading ? (
            <LoadingState label="Loading transactions…" />
          ) : txns.length === 0 ? (
            <EmptyState
              title="No transactions recorded"
              description="Completed payment actions executed via /gateway/execute appear here."
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                  <tr>
                    <th className="px-4 py-2.5">Transaction ID</th>
                    <th className="px-4 py-2.5">Agent</th>
                    <th className="px-4 py-2.5">Resource</th>
                    <th className="px-4 py-2.5">Amount</th>
                    <th className="px-4 py-2.5">Status</th>
                    <th className="px-4 py-2.5">Approval</th>
                    <th className="px-4 py-2.5">Created</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {txns.map((tx) => (
                    <tr key={tx.transaction_id} className="hover:bg-panel/40">
                      <td className="px-4 py-2.5 font-mono text-sky-400">
                        {tx.transaction_id}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-slate-300">
                        {shortId(tx.agent_id)}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-slate-300">
                        {tx.resource || "—"}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-slate-100">
                        {formatInrMinor(tx.amount_minor, tx.currency)}
                      </td>
                      <td className="px-4 py-2.5">
                        <Badge tone={statusTone(tx.status)}>{tx.status}</Badge>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-muted">
                        {shortId(tx.approval_id)}
                      </td>
                      <td className="px-4 py-2.5 text-muted">
                        {formatTimestamp(tx.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <Modal
        open={Boolean(selectedEvent)}
        onClose={() => setSelectedEvent(null)}
        title={selectedEvent ? `Audit Event #${selectedEvent.event_id}` : "Event"}
        maxWidth="max-w-2xl"
      >
        {selectedEvent && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2 rounded bg-panel p-3 font-mono">
              <p>Type: {selectedEvent.event_type}</p>
              <p>Source: {selectedEvent.source || "—"}</p>
              <p>Request ID: {selectedEvent.request_id || "—"}</p>
              <p>Workflow ID: {selectedEvent.workflow_id || "—"}</p>
              <p>Policy: {selectedEvent.policy_id || "—"} (v{selectedEvent.policy_version ?? "—"})</p>
              <p>Time: {formatTimestamp(selectedEvent.timestamp)}</p>
            </div>
            <div>
              <p className="mb-1 text-muted">Sanitized Event Details</p>
              <pre className="max-h-72 overflow-auto rounded bg-background p-3 font-mono text-[11px] text-slate-200">
                {JSON.stringify(selectedEvent.details, null, 2)}
              </pre>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

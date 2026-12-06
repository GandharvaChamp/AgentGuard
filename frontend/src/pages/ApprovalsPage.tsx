import { useCallback, useEffect, useState } from "react";
import { Check, RefreshCw, X } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { ApiClientError } from "@/services/api/client";
import type { Approval, ApprovalStatus } from "@/types/api";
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

export function ApprovalsPage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [statusFilter, setStatusFilter] = useState<"" | ApprovalStatus>("PENDING");
  const [selected, setSelected] = useState<Approval | null>(null);

  // Decision confirmation modal
  const [decisionTarget, setDecisionTarget] = useState<{
    approval: Approval;
    decision: "GRANTED" | "REJECTED";
  } | null>(null);
  const [decidedBy, setDecidedBy] = useState("security-operator");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listApprovals({
        status: statusFilter || undefined,
        limit: 100,
      });
      setApprovals(res.items);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load approvals."
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void load();
    const h = () => void load();
    window.addEventListener("agentguard-auth-changed", h);
    return () => window.removeEventListener("agentguard-auth-changed", h);
  }, [load]);

  const handleDecision = async () => {
    if (!decisionTarget || !decidedBy.trim()) return;
    setSubmitting(true);
    setError(null);
    try {
      const updated = await api.decideApproval(
        decisionTarget.approval.approval_id,
        {
          decision: decisionTarget.decision,
          decided_by: decidedBy.trim(),
          note: note.trim() || null,
        }
      );
      setNotice(
        `Approval ${updated.approval_id} marked ${updated.status} by ${updated.decided_by}.`
      );
      setDecisionTarget(null);
      setNote("");
      setSelected(null);
      await load();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to submit approval decision."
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
            Human Approvals
          </h1>
          <p className="text-xs text-muted">
            Review and decide high-risk operations paused by REQUIRE_APPROVAL gateway decisions.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as "" | ApprovalStatus)}
          >
            <option value="">All statuses</option>
            <option value="PENDING">PENDING</option>
            <option value="GRANTED">GRANTED</option>
            <option value="CONSUMED">CONSUMED</option>
            <option value="REJECTED">REJECTED</option>
            <option value="EXPIRED">EXPIRED</option>
            <option value="EXECUTION_FAILED">EXECUTION_FAILED</option>
          </Select>
          <Button variant="secondary" size="sm" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        </div>
      </div>

      {error && <AlertBanner tone="danger" message={error} onDismiss={() => setError(null)} />}
      {notice && (
        <AlertBanner tone="success" message={notice} onDismiss={() => setNotice(null)} />
      )}

      <Card>
        <CardHeader
          title="Approval Queue"
          subtitle={`${approvals.length} record(s) matching filter`}
        />
        {loading ? (
          <LoadingState label="Loading approvals…" />
        ) : approvals.length === 0 ? (
          <EmptyState
            title="No approvals match this filter"
            description="When an agent triggers a REQUIRE_APPROVAL policy rule, the request appears here for human confirmation."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                <tr>
                  <th className="px-4 py-2.5">Approval ID</th>
                  <th className="px-4 py-2.5">Gateway Description</th>
                  <th className="px-4 py-2.5">Agent</th>
                  <th className="px-4 py-2.5">Amount</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Expires</th>
                  <th className="px-4 py-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {approvals.map((a) => (
                  <tr key={a.approval_id} className="hover:bg-panel/40">
                    <td className="px-4 py-3 font-mono">
                      <button
                        type="button"
                        onClick={() => setSelected(a)}
                        className="text-sky-400 hover:underline"
                      >
                        {shortId(a.approval_id, 18)}
                      </button>
                    </td>
                    <td className="px-4 py-3 text-slate-200">
                      {a.description || `${a.tool}.${a.action}`}
                    </td>
                    <td className="px-4 py-3 font-mono text-muted">
                      {shortId(a.agent_id)}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200">
                      {formatInrMinor(a.amount_minor, a.currency || "INR")}
                    </td>
                    <td className="px-4 py-3">
                      <Badge tone={statusTone(a.status)}>{a.status}</Badge>
                    </td>
                    <td className="px-4 py-3 text-muted">
                      {formatTimestamp(a.expires_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {a.status === "PENDING" ? (
                        <div className="inline-flex gap-1.5">
                          <Button
                            size="sm"
                            onClick={() =>
                              setDecisionTarget({ approval: a, decision: "GRANTED" })
                            }
                          >
                            <Check className="h-3.5 w-3.5" />
                            Approve
                          </Button>
                          <Button
                            variant="danger"
                            size="sm"
                            onClick={() =>
                              setDecisionTarget({ approval: a, decision: "REJECTED" })
                            }
                          >
                            <X className="h-3.5 w-3.5" />
                            Reject
                          </Button>
                        </div>
                      ) : (
                        <span className="text-muted">
                          {a.decided_by ? `by ${a.decided_by}` : "Decided"}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Detail Modal */}
      <Modal
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={selected ? `Approval ${selected.approval_id}` : "Approval Detail"}
        maxWidth="max-w-xl"
      >
        {selected && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-3 rounded bg-panel p-3">
              <div>
                <p className="text-muted">Status</p>
                <Badge tone={statusTone(selected.status)}>{selected.status}</Badge>
              </div>
              <div>
                <p className="text-muted">Amount</p>
                <p className="font-mono text-slate-100">
                  {formatInrMinor(selected.amount_minor, selected.currency || "INR")}
                </p>
              </div>
              <div>
                <p className="text-muted">Request ID</p>
                <p className="font-mono text-slate-200">{selected.request_id}</p>
              </div>
              <div>
                <p className="text-muted">Idempotency Key</p>
                <p className="font-mono text-slate-200">{selected.idempotency_key}</p>
              </div>
              <div>
                <p className="text-muted">Policy</p>
                <p className="font-mono text-slate-200">
                  {selected.policy_id} (v{selected.policy_version})
                </p>
              </div>
              <div>
                <p className="text-muted">Payload Hash</p>
                <p className="truncate font-mono text-slate-300">
                  {selected.payload_hash}
                </p>
              </div>
            </div>
            <div>
              <p className="text-muted">Gateway-Generated Description</p>
              <p className="mt-1 rounded bg-panel p-2.5 text-slate-200">
                {selected.description || "—"}
              </p>
            </div>
          </div>
        )}
      </Modal>

      {/* Confirm Decision Modal */}
      <Modal
        open={Boolean(decisionTarget)}
        onClose={() => setDecisionTarget(null)}
        title={
          decisionTarget
            ? `Confirm ${decisionTarget.decision} Decision`
            : "Confirm Decision"
        }
      >
        {decisionTarget && (
          <div className="space-y-4 text-xs">
            <AlertBanner
              tone={decisionTarget.decision === "GRANTED" ? "warning" : "info"}
              message={
                decisionTarget.decision === "GRANTED"
                  ? `You are about to GRANT ${decisionTarget.approval.approval_id} (${formatInrMinor(
                      decisionTarget.approval.amount_minor,
                      decisionTarget.approval.currency || "INR"
                    )}). The agent may then execute this exact bound request once.`
                  : `You are about to REJECT ${decisionTarget.approval.approval_id}. The request will not execute.`
              }
            />
            <div>
              <label className="mb-1 block font-medium text-slate-300">
                Decided By *
              </label>
              <Input
                value={decidedBy}
                onChange={(e) => setDecidedBy(e.target.value)}
                required
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-slate-300">
                Note (optional)
              </label>
              <Input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Reason for decision"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setDecisionTarget(null)}
              >
                Cancel
              </Button>
              <Button
                variant={decisionTarget.decision === "REJECTED" ? "danger" : "primary"}
                size="sm"
                disabled={submitting || !decidedBy.trim()}
                onClick={() => void handleDecision()}
              >
                {submitting ? "Submitting…" : `Confirm ${decisionTarget.decision}`}
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

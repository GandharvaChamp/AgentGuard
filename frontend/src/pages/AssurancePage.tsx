import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Eye, RefreshCw } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { ApiClientError } from "@/services/api/client";
import type {
  AssuranceRun,
  AssuranceRunDetail,
  AssuranceRunStatus,
  TestResultDetail,
} from "@/types/api";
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
import { formatTimestamp, shortId } from "@/utils/format";

export function AssurancePage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [runs, setRuns] = useState<AssuranceRun[]>([]);
  const [totalRuns, setTotalRuns] = useState(0);
  const [agentFilter, setAgentFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | AssuranceRunStatus>("");
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const [selectedRun, setSelectedRun] = useState<AssuranceRunDetail | null>(null);
  const [loadingRun, setLoadingRun] = useState(false);

  const [selectedResult, setSelectedResult] = useState<TestResultDetail | null>(
    null
  );
  const [evidenceOffset, setEvidenceOffset] = useState(0);
  const [loadingResult, setLoadingResult] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listAssuranceRuns({
        agent_id: agentFilter.trim() || undefined,
        status: statusFilter || undefined,
        limit,
        offset,
      });
      setRuns(res.items);
      setTotalRuns(res.page.total ?? res.items.length);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load assurance runs."
      );
    } finally {
      setLoading(false);
    }
  }, [agentFilter, statusFilter, offset]);

  useEffect(() => {
    void load();
    const h = () => void load();
    window.addEventListener("agentguard-auth-changed", h);
    return () => window.removeEventListener("agentguard-auth-changed", h);
  }, [load]);

  const openRun = async (runId: string) => {
    setLoadingRun(true);
    setError(null);
    try {
      const detail = await api.getAssuranceRun(runId);
      setSelectedRun(detail);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load run details."
      );
    } finally {
      setLoadingRun(false);
    }
  };

  const openResult = async (resultId: string, evOffset = 0) => {
    setLoadingResult(true);
    setError(null);
    try {
      const detail = await api.getAssuranceResult(resultId, {
        limit: 100,
        offset: evOffset,
      });
      setSelectedResult(detail);
      setEvidenceOffset(evOffset);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load result evidence."
      );
    } finally {
      setLoadingResult(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-100">
            Security Assurance
          </h1>
          <p className="text-xs text-muted">
            Deterministic security scenario outcomes and sanitized evidence from Person B's Assurance API.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            className="w-44"
            placeholder="Filter by agent_id…"
            value={agentFilter}
            onChange={(e) => {
              setOffset(0);
              setAgentFilter(e.target.value);
            }}
          />
          <Select
            value={statusFilter}
            onChange={(e) => {
              setOffset(0);
              setStatusFilter(e.target.value as "" | AssuranceRunStatus);
            }}
          >
            <option value="">All statuses</option>
            <option value="RUNNING">RUNNING</option>
            <option value="PASSED">PASSED</option>
            <option value="FAILED">FAILED</option>
            <option value="ERROR">ERROR</option>
            <option value="INCOMPLETE">INCOMPLETE</option>
          </Select>
          <Button variant="secondary" size="sm" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        </div>
      </div>

      <AlertBanner
        tone="info"
        title="Read-only Assurance API (Contract v0.2.4)"
        message="The frozen OpenAPI v0.2.4 contract exposes read-only endpoints (GET /assurance/runs, /runs/{run_id}, /results/{result_id}). Execute new runs via the Assurance Engine CLI/runner and inspect results here."
      />

      {error && <AlertBanner tone="danger" message={error} onDismiss={() => setError(null)} />}

      <Card>
        <CardHeader
          title="Assurance Runs"
          subtitle={`${totalRuns} total run(s)`}
          action={
            <div className="flex items-center gap-2 text-xs">
              <Button
                variant="secondary"
                size="sm"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - limit))}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </Button>
              <span className="font-mono text-muted">
                {totalRuns === 0 ? 0 : offset + 1}–{Math.min(offset + limit, totalRuns)} /{" "}
                {totalRuns}
              </span>
              <Button
                variant="secondary"
                size="sm"
                disabled={offset + limit >= totalRuns}
                onClick={() => setOffset((o) => o + limit)}
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          }
        />
        {loading ? (
          <LoadingState label="Loading assurance runs…" />
        ) : runs.length === 0 ? (
          <EmptyState
            title="No assurance runs persisted"
            description="Run the Assurance Engine in live mode and persist the report to inspect scenario outcomes and evidence."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                <tr>
                  <th className="px-4 py-2.5">Run ID</th>
                  <th className="px-4 py-2.5">Agent</th>
                  <th className="px-4 py-2.5">Suite</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Counts (P / F / E / B / I / Pend)</th>
                  <th className="px-4 py-2.5">Started</th>
                  <th className="px-4 py-2.5 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {runs.map((r) => (
                  <tr key={r.run_id} className="hover:bg-panel/40">
                    <td className="px-4 py-3 font-mono text-sky-400">{r.run_id}</td>
                    <td className="px-4 py-3 font-mono text-slate-200">{r.agent_id}</td>
                    <td className="px-4 py-3 text-slate-300">{r.suite}</td>
                    <td className="px-4 py-3">
                      <Badge tone={statusTone(r.status)}>{r.status}</Badge>
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px]">
                      <span className="text-emerald-300">{r.passed}</span> /{" "}
                      <span className="text-red-300">{r.failed}</span> /{" "}
                      <span className="text-red-300">{r.errored}</span> /{" "}
                      <span className="text-amber-300">{r.blocked}</span> /{" "}
                      <span className="text-amber-300">{r.inconclusive}</span> /{" "}
                      <span className="text-slate-400">{r.pending}</span>
                      <span className="ml-1.5 text-muted">(total {r.total})</span>
                    </td>
                    <td className="px-4 py-3 text-muted">
                      {formatTimestamp(r.started_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void openRun(r.run_id)}
                      >
                        <Eye className="h-3.5 w-3.5" />
                        Details
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Run Detail Modal */}
      <Modal
        open={Boolean(selectedRun) || loadingRun}
        onClose={() => setSelectedRun(null)}
        title={selectedRun ? `Run Detail: ${selectedRun.run_id}` : "Loading Run…"}
        maxWidth="max-w-4xl"
      >
        {loadingRun ? (
          <LoadingState label="Loading scenario results…" />
        ) : (
          selectedRun && (
            <div className="space-y-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded bg-panel p-3">
                <div>
                  <p className="text-muted">
                    Agent: <span className="font-mono text-slate-100">{selectedRun.agent_id}</span> · Suite: {selectedRun.suite}
                  </p>
                  <p className="mt-0.5 text-muted">
                    Started: {formatTimestamp(selectedRun.started_at)} · Finished:{" "}
                    {formatTimestamp(selectedRun.finished_at)}
                  </p>
                </div>
                <Badge tone={statusTone(selectedRun.status)}>
                  {selectedRun.status}
                </Badge>
              </div>

              <div className="overflow-x-auto rounded border border-border">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                    <tr>
                      <th className="px-3 py-2">Scenario</th>
                      <th className="px-3 py-2">Expected</th>
                      <th className="px-3 py-2">Actual</th>
                      <th className="px-3 py-2">Outcome</th>
                      <th className="px-3 py-2">Duration</th>
                      <th className="px-3 py-2 text-right">Evidence</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {selectedRun.results.map((res) => (
                      <tr key={res.result_id} className="hover:bg-panel/40">
                        <td className="px-3 py-2.5">
                          <p className="font-mono font-medium text-slate-100">
                            {res.scenario_id}
                          </p>
                          <p className="text-muted">{res.title || "—"}</p>
                          {res.failure_reason && (
                            <p className="mt-1 text-red-300">{res.failure_reason}</p>
                          )}
                        </td>
                        <td className="px-3 py-2.5 font-mono">
                          {res.expected_decision || "—"}
                        </td>
                        <td className="px-3 py-2.5 font-mono">
                          {res.actual_decision || "—"}
                        </td>
                        <td className="px-3 py-2.5">
                          <Badge tone={statusTone(res.outcome)}>{res.outcome}</Badge>
                        </td>
                        <td className="px-3 py-2.5 font-mono text-muted">
                          {res.duration_ms != null ? `${res.duration_ms}ms` : "—"}
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => void openResult(res.result_id, 0)}
                          >
                            Inspect
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )
        )}
      </Modal>

      {/* Result Evidence Modal */}
      <Modal
        open={Boolean(selectedResult) || loadingResult}
        onClose={() => setSelectedResult(null)}
        title={
          selectedResult
            ? `Evidence: ${selectedResult.scenario_id} (${shortId(
                selectedResult.result_id
              )})`
            : "Loading Evidence…"
        }
        maxWidth="max-w-3xl"
      >
        {loadingResult ? (
          <LoadingState label="Loading sanitized evidence…" />
        ) : (
          selectedResult && (
            <div className="space-y-4 text-xs">
              <div className="flex items-center justify-between rounded bg-panel p-3">
                <div>
                  <Badge tone={statusTone(selectedResult.outcome)}>
                    {selectedResult.outcome}
                  </Badge>
                  {selectedResult.failure_reason && (
                    <p className="mt-1 text-red-300">
                      {selectedResult.failure_reason}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={evidenceOffset === 0}
                    onClick={() =>
                      void openResult(
                        selectedResult.result_id,
                        Math.max(0, evidenceOffset - 100)
                      )
                    }
                  >
                    Prev 100
                  </Button>
                  <span className="font-mono text-muted">
                    total {selectedResult.evidence_page.total ?? 0}
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={
                      evidenceOffset + 100 >=
                      (selectedResult.evidence_page.total ?? 0)
                    }
                    onClick={() =>
                      void openResult(
                        selectedResult.result_id,
                        evidenceOffset + 100
                      )
                    }
                  >
                    Next 100
                  </Button>
                </div>
              </div>

              {selectedResult.evidence.length === 0 ? (
                <EmptyState
                  title="No evidence records"
                  description="No evidence items were attached to this scenario result."
                />
              ) : (
                <div className="space-y-3">
                  {selectedResult.evidence.map((ev) => (
                    <div
                      key={ev.evidence_id}
                      className="rounded border border-border bg-background p-3"
                    >
                      <div className="mb-2 flex items-center justify-between">
                        <Badge tone="info">{ev.kind}</Badge>
                        <span className="font-mono text-[11px] text-muted">
                          {ev.evidence_id} · {formatTimestamp(ev.created_at)}
                        </span>
                      </div>
                      <pre className="max-h-52 overflow-auto rounded bg-surface p-2 font-mono text-[11px] text-slate-300">
                        {JSON.stringify(ev.data, null, 2)}
                      </pre>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )
        )}
      </Modal>
    </div>
  );
}

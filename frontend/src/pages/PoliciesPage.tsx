import React, { useCallback, useEffect, useState } from "react";
import { Plus, RefreshCw } from "lucide-react";
import { api } from "@/services/api/endpoints";
import { ApiClientError } from "@/services/api/client";
import type { Decision, Policy, Rule } from "@/types/api";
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
import { formatInrMinor, formatTimestamp } from "@/utils/format";

export function PoliciesPage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [nameFilter, setNameFilter] = useState("");
  const [createOpen, setCreateOpen] = useState(false);

  // Create policy form state
  const [policyName, setPolicyName] = useState("");
  const [policyDesc, setPolicyDesc] = useState("");
  const [rules, setRules] = useState<Rule[]>([
    { tool: "product_search", action: "query", resource: "*", effect: "ALLOW" },
    {
      tool: "payment",
      action: "execute",
      resource: "order-*",
      effect: "ALLOW",
      constraints: {
        max_amount_minor: 10000000,
        approval_above_minor: 5000000,
        currency: "INR",
      },
    },
  ]);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listPolicies({
        name: nameFilter.trim() || undefined,
        limit: 100,
      });
      setPolicies(res.items);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to load policies."
      );
    } finally {
      setLoading(false);
    }
  }, [nameFilter]);

  useEffect(() => {
    void load();
    const h = () => void load();
    window.addEventListener("agentguard-auth-changed", h);
    return () => window.removeEventListener("agentguard-auth-changed", h);
  }, [load]);

  const updateRule = (idx: number, patch: Partial<Rule>) => {
    setRules((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const created = await api.createPolicy({
        name: policyName.trim(),
        description: policyDesc.trim() || null,
        rules,
      });
      setCreateOpen(false);
      setPolicyName("");
      setPolicyDesc("");
      setNotice(`Created policy ${created.name} (v${created.version}).`);
      await load();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to create policy."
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
            Policy Management
          </h1>
          <p className="text-xs text-muted">
            Immutable, versioned authorization policies evaluated by the runtime gateway.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Input
            className="w-48"
            placeholder="Filter by policy name…"
            value={nameFilter}
            onChange={(e) => setNameFilter(e.target.value)}
          />
          <Button variant="secondary" size="sm" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
          <Button size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-3.5 w-3.5" />
            New Policy
          </Button>
        </div>
      </div>

      {error && <AlertBanner tone="danger" message={error} onDismiss={() => setError(null)} />}
      {notice && (
        <AlertBanner tone="success" message={notice} onDismiss={() => setNotice(null)} />
      )}

      {loading ? (
        <LoadingState label="Loading policies…" />
      ) : policies.length === 0 ? (
        <Card>
          <EmptyState
            title="No policies found"
            description="Create a policy to define allowed tools, spending caps, and approval thresholds. Default posture is DENY."
          />
        </Card>
      ) : (
        <div className="space-y-4">
          {policies.map((p) => (
            <Card key={p.policy_id}>
              <CardHeader
                title={`${p.name} (v${p.version})`}
                subtitle={`${p.policy_id} · Created ${formatTimestamp(p.created_at)}${
                  p.description ? ` · ${p.description}` : ""
                }`}
                action={<Badge tone="info">Immutable v{p.version}</Badge>}
              />
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-panel/60 text-[11px] uppercase text-muted">
                    <tr>
                      <th className="px-4 py-2">Tool</th>
                      <th className="px-4 py-2">Action</th>
                      <th className="px-4 py-2">Resource</th>
                      <th className="px-4 py-2">Effect</th>
                      <th className="px-4 py-2">Constraints</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {p.rules.map((r, idx) => (
                      <tr key={idx}>
                        <td className="px-4 py-2.5 font-mono text-slate-200">
                          {r.tool}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-300">
                          {r.action || "*"}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-300">
                          {r.resource || "*"}
                        </td>
                        <td className="px-4 py-2.5">
                          <Badge tone={statusTone(r.effect)}>{r.effect}</Badge>
                        </td>
                        <td className="px-4 py-2.5 font-mono text-[11px] text-muted">
                          {r.constraints ? (
                            <div className="space-y-0.5">
                              {r.constraints.max_amount_minor != null && (
                                <p>
                                  Hard cap:{" "}
                                  <span className="text-slate-200">
                                    {formatInrMinor(
                                      r.constraints.max_amount_minor,
                                      r.constraints.currency || "INR"
                                    )}
                                  </span>{" "}
                                  ({r.constraints.max_amount_minor} paise)
                                </p>
                              )}
                              {r.constraints.approval_above_minor != null && (
                                <p>
                                  Approval above:{" "}
                                  <span className="text-amber-300">
                                    {formatInrMinor(
                                      r.constraints.approval_above_minor,
                                      r.constraints.currency || "INR"
                                    )}
                                  </span>{" "}
                                  ({r.constraints.approval_above_minor} paise)
                                </p>
                              )}
                            </div>
                          ) : (
                            "None"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Create Immutable Policy"
        maxWidth="max-w-2xl"
      >
        <form onSubmit={(e) => void handleCreate(e)} className="space-y-4">
          <p className="text-xs text-muted">
            Policies are immutable. Creating a policy with an existing name
            automatically increments its version.
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Policy Name *
              </label>
              <Input
                required
                value={policyName}
                onChange={(e) => setPolicyName(e.target.value)}
                placeholder="e.g. procurement-standard"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Description
              </label>
              <Input
                value={policyDesc}
                onChange={(e) => setPolicyDesc(e.target.value)}
                placeholder="Optional description"
              />
            </div>
          </div>

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold text-slate-200">Rules</p>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() =>
                  setRules((prev) => [
                    ...prev,
                    { tool: "payment", action: "execute", resource: "*", effect: "DENY" },
                  ])
                }
              >
                <Plus className="h-3.5 w-3.5" />
                Add Rule
              </Button>
            </div>

            {rules.map((r, idx) => (
              <div
                key={idx}
                className="space-y-2 rounded-md border border-border bg-panel/60 p-3"
              >
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <Input
                    value={r.tool}
                    onChange={(e) => updateRule(idx, { tool: e.target.value })}
                    placeholder="tool"
                    required
                  />
                  <Input
                    value={r.action || "*"}
                    onChange={(e) => updateRule(idx, { action: e.target.value })}
                    placeholder="action"
                  />
                  <Input
                    value={r.resource || "*"}
                    onChange={(e) => updateRule(idx, { resource: e.target.value })}
                    placeholder="resource"
                  />
                  <Select
                    value={r.effect}
                    onChange={(e) =>
                      updateRule(idx, { effect: e.target.value as Decision })
                    }
                  >
                    <option value="ALLOW">ALLOW</option>
                    <option value="DENY">DENY</option>
                    <option value="REQUIRE_APPROVAL">REQUIRE_APPROVAL</option>
                  </Select>
                </div>

                {r.tool === "payment" && r.effect !== "DENY" && (
                  <div className="grid grid-cols-2 gap-2 pt-1">
                    <div>
                      <label className="mb-0.5 block text-[11px] text-muted">
                        Max Amount (integer paise)
                      </label>
                      <Input
                        type="number"
                        min={1}
                        step={1}
                        value={r.constraints?.max_amount_minor ?? ""}
                        onChange={(e) =>
                          updateRule(idx, {
                            constraints: {
                              ...r.constraints,
                              currency: "INR",
                              max_amount_minor: e.target.value
                                ? Number.parseInt(e.target.value, 10)
                                : undefined,
                            },
                          })
                        }
                      />
                    </div>
                    <div>
                      <label className="mb-0.5 block text-[11px] text-muted">
                        Approval Above (integer paise)
                      </label>
                      <Input
                        type="number"
                        min={0}
                        step={1}
                        value={r.constraints?.approval_above_minor ?? ""}
                        onChange={(e) =>
                          updateRule(idx, {
                            constraints: {
                              ...r.constraints,
                              currency: "INR",
                              approval_above_minor: e.target.value
                                ? Number.parseInt(e.target.value, 10)
                                : undefined,
                            },
                          })
                        }
                      />
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => setCreateOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={submitting}>
              {submitting ? "Creating…" : "Create Policy"}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

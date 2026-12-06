import React, { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import {
  Activity,
  Bot,
  CheckSquare,
  FileText,
  KeyRound,
  LayoutDashboard,
  Shield,
  ShieldCheck,
  ShoppingCart,
} from "lucide-react";
import { api } from "@/services/api/endpoints";
import {
  API_BASE_URL,
  clearSessionKeys,
  getSessionAdminKey,
  getSessionAssuranceKey,
  setSessionAdminKey,
  setSessionAssuranceKey,
} from "@/services/api/client";
import { Badge, Button, Input, Modal } from "@/components/common/ui";
import { cn } from "@/utils/format";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/agents", label: "Agents", icon: Bot },
  { to: "/policies", label: "Policies", icon: Shield },
  { to: "/approvals", label: "Approvals", icon: CheckSquare },
  { to: "/assurance", label: "Assurance", icon: ShieldCheck },
  { to: "/audit", label: "Audit & Transactions", icon: FileText },
  { to: "/agent", label: "Procurement Agent", icon: ShoppingCart },
];

export function AppLayout() {
  const [health, setHealth] = useState<"checking" | "ok" | "offline">("checking");
  const [dbReady, setDbReady] = useState<boolean | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [adminInput, setAdminInput] = useState(getSessionAdminKey());
  const [assuranceInput, setAssuranceInput] = useState(getSessionAssuranceKey());
  const [hasKey, setHasKey] = useState(
    Boolean(getSessionAdminKey() || getSessionAssuranceKey())
  );

  const checkSystem = async () => {
    setHealth("checking");
    try {
      await api.getHealth();
      setHealth("ok");
      try {
        const r = await api.getReady();
        setDbReady(r.status === "ok");
      } catch {
        setDbReady(false);
      }
    } catch {
      setHealth("offline");
      setDbReady(null);
    }
  };

  useEffect(() => {
    void checkSystem();
    const openAuth = () => setAuthModalOpen(true);
    window.addEventListener("agentguard-open-auth", openAuth);
    return () => window.removeEventListener("agentguard-open-auth", openAuth);
  }, []);

  const handleSaveKeys = (e: React.FormEvent) => {
    e.preventDefault();
    setSessionAdminKey(adminInput);
    setSessionAssuranceKey(assuranceInput);
    setHasKey(Boolean(adminInput.trim() || assuranceInput.trim()));
    setAuthModalOpen(false);
    window.dispatchEvent(new Event("agentguard-auth-changed"));
  };

  const handleClearKeys = () => {
    clearSessionKeys();
    setAdminInput("");
    setAssuranceInput("");
    setHasKey(false);
    setAuthModalOpen(false);
    window.dispatchEvent(new Event("agentguard-auth-changed"));
  };

  return (
    <div className="flex min-h-screen bg-background text-slate-100">
      {/* Sidebar */}
      <aside className="hidden w-64 shrink-0 flex-col border-r border-border bg-surface/70 md:flex">
        <div className="flex items-center gap-2.5 border-b border-border px-5 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-sky-500/15 text-sky-400">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-semibold tracking-tight text-slate-100">
              AgentGuard
            </p>
            <p className="font-mono text-[10px] text-muted">
              CONTRACT v0.2.4
            </p>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
                    isActive
                      ? "bg-sky-500/15 font-medium text-sky-300"
                      : "text-slate-400 hover:bg-panel hover:text-slate-200"
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>

        <div className="border-t border-border p-4 text-xs text-muted">
          <p className="truncate font-mono text-[11px] text-slate-400">
            {API_BASE_URL}
          </p>
          <p className="mt-1 text-[11px]">
            Gateway enforcement active
          </p>
        </div>
      </aside>

      {/* Main content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-surface/50 px-6 py-3">
          <div className="flex flex-wrap items-center gap-2 md:hidden">
            {NAV_ITEMS.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cn(
                    "rounded px-2 py-1 text-xs",
                    isActive
                      ? "bg-sky-500/15 text-sky-300"
                      : "text-slate-400 hover:bg-panel"
                  )
                }
              >
                {item.label}
              </NavLink>
            ))}
          </div>

          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2 text-xs">
              <Activity className="h-3.5 w-3.5 text-muted" />
              <span className="text-muted">Backend:</span>
              {health === "ok" ? (
                <Badge tone="success">Online</Badge>
              ) : health === "checking" ? (
                <Badge tone="neutral">Checking</Badge>
              ) : (
                <Badge tone="danger">Offline</Badge>
              )}
              {dbReady !== null && (
                <Badge tone={dbReady ? "success" : "danger"}>
                  DB {dbReady ? "Ready" : "Unavailable"}
                </Badge>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant={hasKey ? "secondary" : "primary"}
              size="sm"
              onClick={() => setAuthModalOpen(true)}
            >
              <KeyRound className="h-3.5 w-3.5" />
              {hasKey ? "Session Keys Configured" : "Configure API Keys"}
            </Button>
          </div>
        </header>

        <main className="flex-1 p-6">
          <Outlet />
        </main>
      </div>

      <Modal
        open={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        title="Control-Plane Session Credentials"
      >
        <form onSubmit={handleSaveKeys} className="space-y-4">
          <p className="text-xs text-muted">
            Keys are held in <code className="text-slate-300">sessionStorage</code>{" "}
            for this browser tab only and are never written to source code or
            persistent storage.
          </p>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Admin API Key (<code>X-Admin-Key</code>)
            </label>
            <Input
              type="password"
              value={adminInput}
              onChange={(e) => setAdminInput(e.target.value)}
              placeholder="Enter backend ADMIN_API_KEY"
              autoComplete="off"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Assurance Key (<code>X-Assurance-Key</code>, optional)
            </label>
            <Input
              type="password"
              value={assuranceInput}
              onChange={(e) => setAssuranceInput(e.target.value)}
              placeholder="Optional read-only key for Assurance & Audit"
              autoComplete="off"
            />
          </div>
          <div className="flex items-center justify-between pt-2">
            <Button type="button" variant="danger" size="sm" onClick={handleClearKeys}>
              Clear Session Keys
            </Button>
            <div className="flex gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setAuthModalOpen(false)}
              >
                Cancel
              </Button>
              <Button type="submit" size="sm">
                Save for Session
              </Button>
            </div>
          </div>
        </form>
      </Modal>
    </div>
  );
}

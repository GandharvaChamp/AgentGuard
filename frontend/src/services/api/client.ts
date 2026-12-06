import type { ApiErrorPayload } from "@/types/api";

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export const AGENT_API_URL = (
  import.meta.env.VITE_AGENT_API_URL || "http://localhost:8001"
).replace(/\/+$/, "");

const ADMIN_KEY_STORAGE = "agentguard_session_admin_key";
const ASSURANCE_KEY_STORAGE = "agentguard_session_assurance_key";

export function getSessionAdminKey(): string {
  return sessionStorage.getItem(ADMIN_KEY_STORAGE) || "";
}

export function setSessionAdminKey(key: string): void {
  const trimmed = key.trim();
  if (trimmed) {
    sessionStorage.setItem(ADMIN_KEY_STORAGE, trimmed);
  } else {
    sessionStorage.removeItem(ADMIN_KEY_STORAGE);
  }
}

export function getSessionAssuranceKey(): string {
  return sessionStorage.getItem(ASSURANCE_KEY_STORAGE) || "";
}

export function setSessionAssuranceKey(key: string): void {
  const trimmed = key.trim();
  if (trimmed) {
    sessionStorage.setItem(ASSURANCE_KEY_STORAGE, trimmed);
  } else {
    sessionStorage.removeItem(ASSURANCE_KEY_STORAGE);
  }
}

export function clearSessionKeys(): void {
  sessionStorage.removeItem(ADMIN_KEY_STORAGE);
  sessionStorage.removeItem(ASSURANCE_KEY_STORAGE);
}

export class ApiClientError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
  }
}

export type AuthMode = "none" | "admin" | "assurance_or_admin";

interface RequestOptions {
  method?: "GET" | "POST";
  body?: unknown;
  query?: Record<string, string | number | undefined | null>;
  auth?: AuthMode;
  timeoutMs?: number;
  baseUrl?: string;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {}
): Promise<T> {
  const {
    method = "GET",
    body,
    query,
    auth = "admin",
    timeoutMs = 15000,
    baseUrl = API_BASE_URL,
  } = options;

  const url = new URL(`${baseUrl}${path}`);
  if (query) {
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && v !== "") {
        url.searchParams.set(k, String(v));
      }
    }
  }

  const headers: Record<string, string> = {};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  if (auth === "admin") {
    const adminKey = getSessionAdminKey();
    if (adminKey) {
      headers["X-Admin-Key"] = adminKey;
    }
  } else if (auth === "assurance_or_admin") {
    const assuranceKey = getSessionAssuranceKey();
    const adminKey = getSessionAdminKey();
    if (assuranceKey) {
      headers["X-Assurance-Key"] = assuranceKey;
    } else if (adminKey) {
      headers["X-Admin-Key"] = adminKey;
    }
  }

  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  let resp: Response;
  try {
    resp = await fetch(url.toString(), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiClientError(0, "timeout", "Request timed out.");
    }
    throw new ApiClientError(
      0,
      "network_error",
      "Cannot reach backend service. Verify it is running and CORS is configured."
    );
  } finally {
    window.clearTimeout(timer);
  }

  if (!resp.ok) {
    let code = `http_${resp.status}`;
    let detail = `Request failed with HTTP ${resp.status}`;
    try {
      const payload = (await resp.json()) as Partial<ApiErrorPayload>;
      if (typeof payload.error === "string" && payload.error) {
        code = payload.error;
      }
      if (typeof payload.detail === "string" && payload.detail) {
        detail = payload.detail;
      }
    } catch {
      // Ignore non-JSON error bodies
    }
    throw new ApiClientError(resp.status, code, detail);
  }

  return (await resp.json()) as T;
}

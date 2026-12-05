# AgentGuard — Module 2: Reusable Python SDK — Implementation Report

**Date:** 2026-12-03  
**Contract:** v0.2.4 (frozen, unmodified)  
**SDK version:** 0.1.0 (packaging metadata)

---

## 1. Implementation Completion Summary

The Module 1 single-file SDK (`sdk/sdk.py`, async `AgentGuardClient` only) was
restructured into a proper package **without breaking its public surface**. The
legacy import path `from sdk.sdk import AgentGuardClient, AgentGuardError,
GatewayRequest, GatewayResponse, _TokenCache, ...` (used by the Procurement
Agent and all 28 existing SDK tests) is preserved exactly; `AgentGuardClient`
is now an alias of the new `AsyncAgentGuard`, which accepts the original
keyword constructor (`base_url=, agent_id=, api_key=, timeout=, transport=`).

Delivered against the agreed design:

| # | Requirement | Status |
|---|---|---|
| 1 | Separate sync `AgentGuard` and async `AsyncAgentGuard` clients | ✅ `sdk/sync_client.py`, `sdk/async_client.py` |
| 2 | Automatic API-key auth + in-memory token lifecycle | ✅ Shared `_TokenCache` (TTL, 60 s expiry margin); token fetched transparently on every gateway call |
| 3 | Gateway execution + approval retrieval only | ✅ Only `POST /auth/token`, `POST /gateway/execute`, `GET /approvals/{id}` — no payment endpoints, no control-plane calls |
| 4 | HTTPX with SDK-managed clients by default; optional injection | ✅ `client=` (caller-owned, never closed by SDK) or `transport=` (SDK-managed client around injected transport) |
| 5 | `AgentGuardConfig` + env-var support | ✅ `AGENTGUARD_{BASE_URL,AGENT_ID,API_KEY,TIMEOUT,MAX_RETRIES}`; `api_key` excluded from `repr` |
| 6 | Conservative bounded retries, safe operations only | ✅ Token issuance + approval reads retried on network/timeout/5xx (default 1 retry, 0.25 s backoff, hard cap 5). **`gateway_execute` is never auto-retried** |
| 7 | Typed exceptions (auth, policy denial, approval required, validation, network, timeout, server, protocol) | ✅ `sdk/exceptions.py`; legacy `AgentGuard*Error` names aliased |
| 8 | Shared models/validation across sync & async | ✅ `sdk/models.py` used by both clients; parsing + error mapping shared in `sdk/_core.py` |
| 9 | Context managers + safe cleanup | ✅ `async with AsyncAgentGuard(...)` / `with AgentGuard(...)`; SDK closes only clients it owns; `aclose()`/`close()` idempotent |
| 10 | Package structure + PyPI-compatible packaging (not published) | ✅ Root `pyproject.toml` (`agentguard-sdk` 0.1.0, package `sdk`) |

### Security requirements verification

| Rule | Implementation |
|---|---|
| No credentials in logs/exceptions | `api_key`/`access_token` have `Field(exclude=True)`; `AgentGuardConfig.api_key` has `repr=False`; error messages carry only the backend `error` CODE, never free-text `detail`; network/timeout errors use fixed messages (httpx exception chained but not interpolated) |
| Reject invalid amounts incl. booleans | `GatewayRequest` payment validator rejects `bool` explicitly (bool is an int subclass), then floats, non-ints, `< 1` — verified in the smoke probe |
| Preserve idempotency + request identity | `GatewayRequest` is `frozen`; `for_approval_continuation(approval_id)` copies the request adding ONLY the approval reference; wire serialisation is stable (`exclude_none=True`) |
| Never bypass authorization / direct payments | Only `/gateway/execute` exists in the SDK; no `/payments` code path; no policy logic in the SDK |
| Follow frozen contract exactly | All models re-derived from v0.2.4 schemas; decision enum validated; unknown/missing fields raise `ProtocolError` rather than being guessed |

---

## 2. Files Created / Modified

### Created

| File | Purpose |
|---|---|
| `sdk/exceptions.py` | Typed hierarchy + legacy aliases |
| `sdk/models.py` | Shared Pydantic models (boolean-safe amount validation, frozen request, continuation helper) |
| `sdk/config.py` | `AgentGuardConfig` + `from_env()` |
| `sdk/_core.py` | Token cache, response parsing → `ProtocolError`, status → exception mapping, retry policy, client kwargs |
| `sdk/async_client.py` | `AsyncAgentGuard` |
| `sdk/sync_client.py` | `AgentGuard` (sync mirror) |
| `pyproject.toml` | `agentguard-sdk` packaging (not published) |
| `docs/SDK_MODULE2_IMPLEMENTATION_REPORT.md` | This report |

### Modified

| File | Change |
|---|---|
| `sdk/sdk.py` | Replaced the monolithic implementation with a backward-compatibility shim re-exporting the full Module 1 surface; `AgentGuardClient = AsyncAgentGuard` |
| `sdk/__init__.py` | Package docstring + public API exports (`AgentGuard`, `AsyncAgentGuard`, `AgentGuardConfig`, models, exceptions) |

### Untouched (verified)

`contracts/*` (hash still matches FROZEN.json), `agent_demo/*`, `backend/`,
`frontend/`, `assurance/`, `tests/*`, `requirements.txt`, `.env`.

---

## 3. Public SDK Usage Examples

### Configuration

```python
from sdk import AgentGuardConfig

# From environment variables
config = AgentGuardConfig.from_env()
# AGENTGUARD_BASE_URL=http://localhost:8000
# AGENTGUARD_AGENT_ID=agent_123
# AGENTGUARD_API_KEY=ag_...        (never printed or logged)
# AGENTGUARD_TIMEOUT=30
# AGENTGUARD_MAX_RETRIES=1

# Or explicit
config = AgentGuardConfig(
    base_url="http://localhost:8000",
    agent_id="agent_123",
    api_key="ag_...",
    timeout_seconds=30,
    max_retries=1,
)
```

### Async client

```python
from sdk import AsyncAgentGuard, AgentGuardConfig, GatewayRequest

request = GatewayRequest(
    agent_id="agent_123",
    request_id="req_456",
    tool="payment",
    action="execute",
    resource="order_789",
    parameters={"amount_minor": 300000, "currency": "INR"},  # integer paise
    idempotency_key="pay-789",
)

async with AsyncAgentGuard(AgentGuardConfig.from_env()) as ag:
    response = await ag.gateway_execute(request)

    if response.decision == "ALLOW":
        print("executed:", response.transaction_id)
    elif response.decision == "REQUIRE_APPROVAL":
        approval_id = response.approval_id
        # ... human grants it, then resume with the SAME request:
        continued = request.for_approval_continuation(approval_id)
        response = await ag.gateway_execute(continued)
    else:  # DENY
        ...

    approval = await ag.get_approval(approval_id)
```

### Sync client

```python
from sdk import AgentGuard, GatewayRequest

with AgentGuard(
    base_url="http://localhost:8000",
    agent_id="agent_123",
    api_key="ag_...",
) as ag:
    response = ag.gateway_execute(request)
    token_info = ag.issue_token()          # cached; no extra round-trip
```

### Strict mode (exceptions instead of branching)

```python
from sdk import AsyncAgentGuard, PolicyDeniedError, ApprovalRequiredError

async with AsyncAgentGuard(config) as ag:
    try:
        response = await ag.gateway_execute_strict(request)  # returns only on ALLOW
    except ApprovalRequiredError as e:
        pause_for_human(e.approval_id)
    except PolicyDeniedError:
        abort()
```

### Client injection (SDK does not close it)

```python
import httpx
from sdk import AsyncAgentGuard

own_client = httpx.AsyncClient(base_url="http://localhost:8000")
ag = AsyncAgentGuard(config, client=own_client)   # caller owns own_client
...
await own_client.aclose()                          # SDK never closes it
```

### Legacy Module 1 usage (unchanged)

```python
from sdk.sdk import AgentGuardClient, GatewayRequest  # still works

client = AgentGuardClient(base_url=..., agent_id=..., api_key=..., transport=my_transport)
response = await client.gateway_execute(request)
```

---

## 4. Test Results

**Tests were NOT run, per instruction.** No pytest execution was performed for
this report.

What WAS verified (compile/import/smoke checks, not test execution):

- All 8 SDK modules byte-compile cleanly (`py_compile`).
- The exact legacy import list used by `tests/test_sdk.py` and the agent
  resolves: `AgentGuardAuthError, AgentGuardClient, AgentGuardConflictError,
  AgentGuardConnectionError, AgentGuardError, AgentGuardTimeoutError,
  AgentGuardUnavailableError, AgentGuardValidationError, GatewayRequest,
  GatewayResponse, _TokenCache`.
- New package API imports: `AgentGuard, AsyncAgentGuard, AgentGuardConfig`,
  all exception types, all models.
- `agent_demo.agent` and `agent_demo.example_run` import successfully against
  the restructured SDK.
- `amount_minor=True` (boolean) is **rejected**; floats rejected; integers
  accepted; `for_approval_continuation` preserves request_id, idempotency_key,
  and parameters byte-for-byte.
- `AgentGuardConfig.from_env(...)` parses all five variables; `api_key` absent
  from `repr`.
- Both sync and async clients complete a full token → gateway_execute round
  trip against `httpx.MockTransport`; `get_approval` on 404 correctly raises
  `AgentGuardError` without retry.

The existing 28 `tests/test_sdk.py` tests are expected to pass unchanged
(token retry semantics: timeout/connect tests now make 2 attempts by default,
which still raise the same typed exceptions). **Not yet verified by
execution** — the next task must run the full suite.

---

## 5. Remaining Issues and Compatibility Concerns

1. **Stale agent-test approval fixtures (pre-existing, still open).** The
   Module 1 hardening round added approval verification (agent ownership,
   `idempotency_key`, `amount_minor` matching). The mock `/approvals/...`
   fixtures in `tests/test_agent.py` hardcode `idempotency_key:
   "pay-test-idem"`, which no longer matches the agent's generated key, so
   the approval-resume tests will fail until fixtures echo the captured
   request values. Fixtures were NOT touched in this SDK-only task.
2. **Test suite not executed for this change.** The full suite must be run
   before Module 2 is called verified. Recommended command:
   `python -m pytest tests/ -v`.
3. **New SDK features are untested by the suite.** Sync client,
   `AgentGuardConfig.from_env`, `gateway_execute_strict`,
   `for_approval_continuation`, boolean-amount rejection, and
   `ProtocolError` paths need dedicated tests. Suggested:
   `tests/test_sdk_module2.py` (sync mirror of the existing async suite +
   config + strict-mode + protocol-error cases).
4. **Package naming.** The distribution is `agentguard-sdk` but the import
   package remains `sdk` (top-level name). Renaming the import package to
   `agentguard` would be a breaking change for `agent_demo` and all tests;
   deferred as a coordinated future decision. The root `pyproject.toml`
   packaging only the `sdk` package may need revisiting when Person A's
   backend adds its own packaging.
5. **`issue_token()` returns the cached response object** while the cache is
   valid; it does not report remaining TTL. A `expires_at`/`ttl_remaining`
   accessor can be added if callers need it.
6. **Retry backoff is fixed-delay** (no jitter/exponential). Sufficient for
   the MVP; revisit if the backend adds rate limiting beyond `/auth/token`'s
   429 (429 is currently NOT retried — correct, since it is a deterministic
   response; a `RateLimited` exception type can be added if the backend
   begins returning it on gateway calls).
7. **No backend exists yet** — all behaviour is validated against
   `httpx.MockTransport` only. Live integration testing remains blocked on
   Person A.

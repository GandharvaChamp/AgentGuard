# AgentGuard — Development Handoff Document

**Contract version:** v0.2.4 (frozen)  
**Last updated:** 2026-12-03  
**Updated by:** Kiro (Module 2 — SDK restructured; tests not yet run)

**Related documents:**
- [Repository Inspection Report](./REPOSITORY_INSPECTION_REPORT.md) — concise pre-implementation assessment
- [Procurement Agent Implementation Report](./PROCUREMENT_AGENT_IMPLEMENTATION_REPORT.md) — full implementation and test verification report (pre-fix baseline: 82 tests)
- [Raw Test Output](./PROCUREMENT_AGENT_TEST_OUTPUT.txt) — pytest terminal output at 82-test baseline
- [SDK Module 2 Implementation Report](./SDK_MODULE2_IMPLEMENTATION_REPORT.md) — SDK package restructure (sync/async clients, config, retries, packaging)

---

## 1. Project Overview

AgentGuard is an AI-agent security and governance platform. Its purpose is to provide a controlled environment where autonomous AI agents can execute tools and perform sensitive operations while enforcing authentication, authorization, policy restrictions, approval workflows, and auditability.

The project demonstrates how autonomous agents can operate under explicit security boundaries.

The platform has two conceptual layers:
- **Runtime / Control Plane** (Person A): backend gateway, identity, policy enforcement, approvals, payments, audit.
- **Agent / Assurance layer** (Person B): LangGraph procurement agent, Python SDK, assurance engine, integration testing.

---

## 2. Team Ownership

### Person A — Core AgentGuard Runtime
- Core backend and gateway (FastAPI)
- Agent authentication and credentials
- Policy evaluation and authorization
- Tool execution enforcement
- Payment execution (internal `/payments`)
- Approval management
- Delegation and permission enforcement
- Authoritative audit events

### Person B — Agent and Assurance Components
- Procurement Agent (LangGraph + Groq)
- Reusable Python SDK (`sdk/`)
- Assurance Engine (`assurance/`)
- Assessment persistence (assurance DB tables)
- Read-only Assurance API endpoints (mounted into backend)
- Integration testing and validation

**Critical boundary:** Person B integrates with Person A's runtime; Person B never duplicates security enforcement logic.

---

## 3. Frozen API Contract

| Property | Value |
|---|---|
| Version | **v0.2.4** (frozen) |
| File | `contracts/openapi.yaml` |
| SHA-256 | `2db68de57e998195af686c121d0eb79a050e287d8a1439b2e530047721e89fa3` |
| Freeze record | `contracts/FROZEN.json` |
| Changelog | `contracts/CONTRACT_CHANGELOG.md` |
| Hash verified | ✅ Computed hash matches FROZEN.json |

The contract must not be changed without both team members agreeing, updating the changelog, and re-freezing. Any required change must bump the version.

### Endpoints summary (all in `contracts/openapi.yaml`)

| Tag | Endpoints |
|---|---|
| System | `GET /health`, `GET /ready` |
| Identity | `POST /agents`, `GET /agents`, `GET /agents/{id}`, `POST /agents/{id}/revoke`, `POST /agents/{id}/rotate-key`, `POST /auth/token` |
| Permissions | `POST /policies`, `GET /policies`, `POST /agents/{id}/policies`, `POST /delegate` |
| Gateway | `POST /gateway/execute` |
| Payments (internal) | `POST /payments`, `GET /transactions` |
| Approvals | `GET /approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/decision` |
| Audit | `GET /audit/events`, `POST /audit/events` (AssuranceKey, SECURITY_TEST_FAILED only) |
| Assurance (Person B) | `GET /assurance/runs`, `GET /assurance/runs/{run_id}`, `GET /assurance/results/{result_id}` |

### Security schemes
- `AgentBearer` — short-lived JWT from `/auth/token`; restricted to gateway and own-approval reads
- `AdminKey` — control-plane operations (`X-Admin-Key` header)
- `InternalServiceKey` — payment adapter only (`X-Internal-Service-Key` header); never issued to agents
- `AssuranceKey` — submit `SECURITY_TEST_FAILED` and read audit events (`X-Assurance-Key` header)

---

## 4. Approved Architecture Decisions

### Language and framework
- Python throughout
- FastAPI for the backend
- LangGraph `StateGraph` for the Procurement Agent
- Groq LLM (via `langchain-groq` or Groq SDK)
- Pydantic for all schema validation
- pytest for all testing

### Payment rules
- All monetary amounts are **integer minor units** (paise for INR)
- Floats are **never** used for payment values
- Agents call `/gateway/execute` only — never `/payments` directly

### Procurement Agent
- Local JSON product catalogue and reviews
- Deterministic product search and ranking (not LLM-generated)
- Scoring formula: `Score = 0.35·P + 0.30·R + 0.25·S + 0.10·V` (all components normalized 0–1)
- Automatic selection of highest-ranked eligible product
- Explicit user confirmation before payment
- In-memory LangGraph checkpointer for the initial MVP
- Python SDK for all gateway communication

### Assurance
- Runs against the live backend over HTTP (not mocked)
- Read-only assurance API endpoints owned and implemented by Person B, mounted by backend
- Assessment persistence in separate DB tables (separate Alembic version folder)
- Evidence sanitized before persistence: redact credentials, tokens, keys, sensitive headers

### Critical security boundaries (non-negotiable)
1. Gateway is the **only** policy enforcement point.
2. Agent must **never** call `/payments` directly.
3. All protected payment execution must go through `/gateway/execute`.
4. LLM must **never** generate or overwrite trusted authorization decisions.
5. LLM must **never** create or overwrite `approval_id` or `transaction_id`.
6. Money is always **integer minor units**. No floats.
7. Credentials must **never** enter LLM prompts, graph state, logs, or assessment evidence.
8. Product descriptions and reviews are **untrusted** (potential prompt-injection sources).
9. `DENY` must stop the protected operation completely.
10. `REQUIRE_APPROVAL` must interrupt the workflow; resume only after valid approval.
11. Payment requests must respect idempotency requirements.
12. Timeouts and gateway errors must **fail closed** — never interpreted as payment success.

---

## 5. Module Roadmap

### Person A modules

| Module | File | Status |
|---|---|---|
| Backend (FastAPI app, routers, DB) | `backend/backend.py` | ⬜ Not started |
| Frontend / Dashboard | `frontend/frontend.py` | ⬜ Not started |

### Person B modules

| Module | File | Status |
|---|---|---|
| Python SDK | `sdk/sdk.py` | ✅ Complete — 28 tests pass |
| Procurement Agent | `agent_demo/agent.py` | ✅ Complete — 15 tests pass |
| Product catalogue data | `agent_demo/catalogue.json` | ✅ Complete — 8 products |
| Review data | `agent_demo/reviews.json` | ✅ Complete — 8 SKUs |
| Catalogue ranking logic | `agent_demo/catalogue.py` | ✅ Complete — 39 tests pass |
| Mock demonstration | `agent_demo/example_run.py` | ✅ Complete — all 3 scenarios run |
| Integration Tests (SDK) | `tests/test_sdk.py` | ✅ 28 tests pass |
| Integration Tests (catalogue) | `tests/test_catalogue.py` | ✅ 39 tests pass |
| Integration Tests (agent) | `tests/test_agent.py` | ✅ 15 tests pass |
| Assurance Engine | `assurance/assurance.py` | ⬜ Not started |

---

## 6. Repository Structure (as of 2026-12-03)

```
AgentGuard/
├── .env                        # GROQ_API_KEY configured (gitignored)
├── .gitignore                  # Only .env
├── LICENSE                     # MIT, 2026
├── README.md                   # One-line description
│
├── contracts/
│   ├── openapi.yaml            # ✅ Frozen API contract v0.2.4
│   ├── FROZEN.json             # ✅ SHA-256 freeze record
│   └── CONTRACT_CHANGELOG.md  # ✅ Full version history (v0.1 → v0.2.4)
│
├── backend/
│   └── backend.py              # ⬜ Empty placeholder
│
├── agent_demo/
│   └── agent.py                # ⬜ Empty placeholder
│
├── assurance/
│   └── assurance.py            # ⬜ Empty placeholder
│
├── sdk/
│   └── sdk.py                  # ⬜ Empty placeholder
│
├── frontend/
│   └── frontend.py             # ⬜ Empty placeholder
│
├── tests/
│   └── test.py                 # ⬜ Empty placeholder
│
└── docs/
    ├── AGENT_PROGRESS.md       # ⚠️  Filesystem anomaly: this is an empty directory, not a file
    └── AGENTGUARD_PROGRESS.md  # ✅ This document
```

### Git history
- Initial commit: `e9a2221` — created all placeholder `.py` files (all empty, 0 bytes)
- Note: `contracts/contracts.py` was created in the initial commit and subsequently deleted (unstaged); replaced by the YAML/JSON/MD contract artifacts which are untracked

### Filesystem anomalies
- `docs/AGENT_PROGRESS.md` is an **empty directory**, not a file. Treat it as an artifact to be removed or ignored.
- `contracts/contracts.py` is tracked by Git as added in the initial commit but does not exist on disk (deleted, unstaged).
- No `requirements.txt`, `pyproject.toml`, or `setup.py` exists anywhere.
- No `.kiro/` directory (no steering files, specs, or agent hooks configured yet).

---

## 7. Dependency Assessment

### No dependency files present
The repository has **no** `requirements.txt`, `pyproject.toml`, or `setup.py`. No Python packages have been declared or installed.

### Required packages (not yet declared) — Person B scope

| Package | Purpose |
|---|---|
| `langgraph` | Procurement Agent StateGraph |
| `langchain-groq` or `groq` | Groq LLM integration |
| `langchain-core` | LangChain base types (tools, messages) |
| `pydantic` | Schema validation throughout |
| `httpx` | Async HTTP client for SDK |
| `pytest` | Test runner |
| `pytest-asyncio` | Async test support |
| `python-dotenv` | Load `.env` for Groq key |

### Required packages (not yet declared) — Person A scope

| Package | Purpose |
|---|---|
| `fastapi` | Web framework |
| `uvicorn` | ASGI server |
| `sqlalchemy` | ORM and DB access |
| `alembic` | DB migrations |
| `pydantic` | Request/response validation |
| `python-jose` or `PyJWT` | JWT token issuance and verification |
| `passlib` / `bcrypt` | API key hashing |
| `httpx` | Internal service calls |

---

## 8. Environment Configuration Readiness

| Item | Status |
|---|---|
| `.env` file present | ✅ |
| `GROQ_API_KEY` configured | ✅ (56 chars, well-formed) |
| `.env` gitignored | ✅ |
| Secret value in any source file | ✅ Not present |
| `python-dotenv` installed | ⬜ Not confirmed (no requirements file) |

The Groq key is present and of expected length. No external API call was made to validate it.

---

## 9. Contract Compatibility

| Check | Status |
|---|---|
| `openapi.yaml` version field | ✅ `0.2.4` |
| SHA-256 matches `FROZEN.json` | ✅ Verified |
| All 4 security schemes present | ✅ `AgentBearer`, `AdminKey`, `InternalServiceKey`, `AssuranceKey` |
| Assurance endpoints present | ✅ `/assurance/runs`, `/assurance/runs/{run_id}`, `/assurance/results/{result_id}` |
| Gateway idempotency rules documented | ✅ |
| Canonical payload hash algorithm documented | ✅ |
| Integer minor-units rule stated | ✅ |
| `pending` count on `AssuranceRun` | ✅ (added in v0.2.4) |
| Evidence size limit (256 KiB) | ✅ |
| Evidence pagination on `TestResultDetail` | ✅ |
| `BLOCKED` and `INCONCLUSIVE` outcomes | ✅ |
| `INCOMPLETE` run status | ✅ |
| Run status precedence documented | ✅ |

---

## 10. Procurement Agent Readiness Assessment

| Component | Expected | Found | Status |
|---|---|---|---|
| LangGraph `StateGraph` | `agent_demo/agent.py` | File is empty | ⬜ Not started |
| Groq LLM integration | Within agent | File is empty | ⬜ Not started |
| Pydantic state/schema models | Within agent or shared | None found | ⬜ Not started |
| Product catalogue (JSON) | `agent_demo/` or similar | Not present | ⬜ Not started |
| Product reviews (JSON) | `agent_demo/` or similar | Not present | ⬜ Not started |
| Deterministic ranking logic | Within agent | None found | ⬜ Not started |
| Python SDK | `sdk/sdk.py` | File is empty | ⬜ Not started |
| In-memory checkpointer | Within agent | None found | ⬜ Not started |
| User confirmation step | Within agent | None found | ⬜ Not started |
| Approval interrupt/resume | Within agent | None found | ⬜ Not started |
| Integration tests | `tests/test.py` | File is empty | ⬜ Not started |

**No LangGraph, Groq, or Pydantic code exists anywhere in the repository.**

### Architecture conflicts
None identified — the repository is clean with no conflicting or partial implementations to work around.

---

## 11. Completed and Verified Tasks

| Task | Date | Verified |
|---|---|---|
| Freeze API contract at v0.2.4 | 2026-11-30 (est.) | ✅ Hash confirmed |
| Write contract changelog | 2026-11-30 (est.) | ✅ |
| Write freeze record (FROZEN.json) | 2026-11-30 (est.) | ✅ |
| Initial repo scaffold (placeholder files) | 2026-11-30 | ✅ |
| Initial inspection and handoff document | 2026-12-03 | ✅ |
| **B-0: Create `requirements.txt`** | 2026-12-03 | ✅ |
| **B-0: Install `langchain-groq`** | 2026-12-03 | ✅ |
| **B-1: Python SDK (`sdk/sdk.py`)** | 2026-12-03 | ✅ 28/28 tests pass |
| **B-2: Product catalogue (`agent_demo/catalogue.json`)** | 2026-12-03 | ✅ 8 products, all integers |
| **B-2: Review data (`agent_demo/reviews.json`)** | 2026-12-03 | ✅ 8 SKUs |
| **B-2: Catalogue ranking logic (`agent_demo/catalogue.py`)** | 2026-12-03 | ✅ 39/39 tests pass |
| **B-3: Procurement Agent (`agent_demo/agent.py`)** | 2026-12-03 | ✅ 15/15 tests pass |
| **B-3a: Targeted fixes to `agent.py`** | 2026-12-03 | ✅ 27/27 tests pass (+12 regression tests) |
| **B-4: Mock demonstration (`agent_demo/example_run.py`)** | 2026-12-03 | ✅ All 3 scenarios run |
| **Module 2: SDK restructure (sync+async, config, retries, packaging)** | 2026-12-03 | ⚠️ Implemented, compile/smoke-verified only — **tests not yet run** (see SDK report) |
| **Total tests** | 2026-12-03 (Module 1 baseline) | ✅ **94/94 passed** |

---

## 12. Partially Implemented Tasks

None.

---

## 13. Pending Tasks

### Person B

**Task B-5: Assurance Engine (`assurance/assurance.py`)**  
Not started. Requires a working backend from Person A before it can be implemented.

### Person A (Runtime — not in Person B's scope)

**Task A-1 through A-8:** Backend, identity, policy, gateway, payments, approvals, audit, delegation. All not started.

---

> **Blocked:** Person B's E2E integration tests (agent against live backend) cannot proceed until Person A delivers a working backend gateway.

---

## 14. Known Issues and Risks

| # | Issue | Severity | Owner |
|---|---|---|---|
| 1 | `docs/AGENT_PROGRESS.md` is an **empty directory** (not a file) | Low | Either |
| 2 | `contracts/contracts.py` tracked in Git but not on disk (deleted, unstaged) | Low | Person A |
| 3 | In-memory MemorySaver: agent state lost on process restart | Low (MVP) | Person B |
| 4 | Windows console `cp1252` cannot display UTF-8 emoji in `example_run.py`; set `PYTHONIOENCODING=utf-8` | Low | Person B |
| 5 | Backend does not exist — SDK cannot be E2E tested without it | High | Person A blocks Person B |
| 6 | Assurance DB migrations need separate Alembic version folder | Medium | Both |
| 7 | Groq key validity not confirmed without a live API call | Low | Person B |
| 8 | `requests` package prints a dependency warning on import (pre-existing env conflict) | Info | Environment |

---

## 15. Testing Status

| Test file | Tests | Status | Notes |
|---|---|---|---|
| `tests/test_sdk.py` | 28 | ⚠️ Pass at last run; **not re-run since Module 2 SDK restructure** | httpx.MockTransport; no backend needed |
| `tests/test_catalogue.py` | 39 | ✅ All pass (last full run) | Pure Python; no I/O needed |
| `tests/test_agent.py` | 27 | ⚠️ Pass at last run; approval-resume fixtures now stale (see next task) | Mocked LLM + MockTransport |
| `tests/test.py` | — | Placeholder (empty) | Reserved for future integration tests |
| **Last full-suite run** | **94** | ✅ **94/94 passed** (before Module 2 restructure + agent.py hardening) | Run: `python -m pytest tests/ -v` |
| E2E integration tests | — | ⬜ Blocked on backend | Requires Person A's live gateway |

**Run command:** `python -m pytest tests/ -v`  
**Run example:** `PYTHONIOENCODING=utf-8 python -m agent_demo.example_run`  
**Verification report:** [`docs/PROCUREMENT_AGENT_IMPLEMENTATION_REPORT.md`](./PROCUREMENT_AGENT_IMPLEMENTATION_REPORT.md)  
**Raw test output:** [`docs/PROCUREMENT_AGENT_TEST_OUTPUT.txt`](./PROCUREMENT_AGENT_TEST_OUTPUT.txt)

---

## 16. Files Changed During This Task

### Session 1 — Inspection and documentation (2026-12-03)

| File | Change |
|---|---|
| `docs/AGENTGUARD_PROGRESS.md` | **Created** (project handoff document) |
| `docs/REPOSITORY_INSPECTION_REPORT.md` | **Created** (pre-implementation inspection report) |

No application source files were modified. No OpenAPI contract was modified. No dependencies were installed.

**Note:** Inspection and documentation do not constitute implementation. No implementation task should be marked complete merely because inspection was performed.

### Session 2 — Module 1 MVP implementation (2026-12-03)

| File | Change |
|---|---|
| `requirements.txt` | **Created** — dependency declarations |
| `sdk/__init__.py` | **Created** — package marker |
| `sdk/sdk.py` | **Created** — `AgentGuardClient`, Pydantic models, exception hierarchy |
| `agent_demo/__init__.py` | **Created** — package marker |
| `agent_demo/catalogue.json` | **Created** — 8 sample products |
| `agent_demo/reviews.json` | **Created** — 8 SKU review records |
| `agent_demo/catalogue.py` | **Created** — deterministic search, filter, ranking |
| `agent_demo/agent.py` | **Created** — LangGraph StateGraph, Groq LLM, 15-step workflow |
| `agent_demo/example_run.py` | **Created** — 3-scenario mock demonstration |
| `tests/__init__.py` | **Created** — package marker |
| `tests/test_sdk.py` | **Created** — 28 SDK unit tests |
| `tests/test_catalogue.py` | **Created** — 39 catalogue/ranking tests |
| `tests/test_agent.py` | **Created** — 15 agent workflow tests |
| `pytest.ini` | **Created** — asyncio_mode=auto, warning filters |
| `langchain-groq` | **Installed** — `pip install langchain-groq` |

No files in `backend/`, `frontend/`, `assurance/`, or `contracts/` were modified.

---

## 17. Exact Next Implementation Task

---

## 17. Exact Next Implementation Task

**Person A — Task A-1: Backend foundation** (unblocked, not started)

Person B's Module 1 is complete and all 94 tests passed at its last full run (mock-based). Module 2 (SDK restructure) is implemented but its test suite has NOT been executed yet.

**Immediate next task (unblocked): verify Module 2**

1. Fix the stale approval fixtures in `tests/test_agent.py` — mock `/approvals/...` responses must echo the captured `agent_id`, `idempotency_key`, and `amount_minor` from the gateway request (required by the Module 1 hardening guards).
2. Run the full suite: `python -m pytest tests/ -v`. Expected: 94 existing tests pass (token timeout/connect tests now make 2 attempts by the new retry default; they still raise the same typed exceptions).
3. Add `tests/test_sdk_module2.py`: sync-client mirror suite, `AgentGuardConfig.from_env`, `gateway_execute_strict` (DENY → PolicyDeniedError, REQUIRE_APPROVAL → ApprovalRequiredError), boolean `amount_minor` rejection, `ProtocolError` on malformed gateway responses, injected-client ownership (SDK must not close it), retry bounds (safe ops retried ≤ max_retries; gateway_execute never retried).

**Then: Person A's backend** (blocks all E2E work)

Once a working `/auth/token` and `/gateway/execute` exist, Person B can run E2E integration tests:
- Register test agent and assign policy via AdminKey
- Run agent against live backend: ALLOW, DENY, REQUIRE_APPROVAL paths
- Verify idempotency_key reuse returns cached outcome
- Verify agent token rejected on control-plane endpoints (403)
- Verify no floats appear in any payment request

**Person B — Task B-5: Assurance Engine** (blocked on Person A's backend)

Implement `assurance/assurance.py` after E2E tests pass. Coordinate with Person A on separate Alembic version folder.

---

*This document is the authoritative handoff record. Update it at the end of every task with completed work, test results, and the new next task.*

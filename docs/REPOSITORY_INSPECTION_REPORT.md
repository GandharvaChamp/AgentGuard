# AgentGuard — Repository Inspection Report

**Inspection date:** 2026-12-03  
**Inspector:** Kiro (automated)  
**Contract version:** v0.2.4 (frozen)  
**Purpose:** Pre-implementation assessment for Procurement Agent (Module 1)

---

## 1. Existing Repository Structure

```
AgentGuard/
├── .env                        # 1 line, GROQ_API_KEY configured
├── .gitignore                  # 1 line, .env only
├── LICENSE                     # MIT License 2026
├── README.md                   # 3 lines, project description
│
├── contracts/
│   ├── openapi.yaml            # 1,443 lines, v0.2.4, hash verified ✅
│   ├── FROZEN.json             # 5 lines, SHA-256 freeze record
│   └── CONTRACT_CHANGELOG.md  # 142 lines, full version history
│
├── backend/
│   └── backend.py              # 0 bytes (empty)
│
├── agent_demo/
│   └── agent.py                # 0 bytes (empty)
│
├── sdk/
│   └── sdk.py                  # 0 bytes (empty)
│
├── assurance/
│   └── assurance.py            # 0 bytes (empty)
│
├── frontend/
│   └── frontend.py             # 0 bytes (empty)
│
├── tests/
│   └── test.py                 # 0 bytes (empty)
│
└── docs/
    ├── AGENT_PROGRESS.md/      # Empty directory (filesystem artifact) ⚠️
    ├── AGENTGUARD_PROGRESS.md  # 696 lines, project handoff document
    └── REPOSITORY_INSPECTION_REPORT.md  # This file
```

**Git status:**
- Current branch: `main` (synced with `origin/main`)
- Last commit: `e9a2221` — initial commit with placeholder files
- Deleted (unstaged): `contracts/contracts.py` (tracked but not on disk)
- Untracked: `.gitignore`, contract artifacts (openapi.yaml, FROZEN.json, CONTRACT_CHANGELOG.md)

---

## 2. File Status Summary

| File | Bytes | Status | Notes |
|---|---|---|---|
| `contracts/openapi.yaml` | 56,038 | ✅ Complete | v0.2.4, hash verified |
| `contracts/FROZEN.json` | 190 | ✅ Complete | SHA-256 matches |
| `contracts/CONTRACT_CHANGELOG.md` | 8,142 | ✅ Complete | v0.1 → v0.2.4 |
| `.env` | 57 | ✅ Complete | GROQ_API_KEY present |
| `.gitignore` | 5 | ✅ Complete | .env gitignored |
| `README.md` | 143 | ✅ Minimal | One-sentence description |
| `backend/backend.py` | 0 | ⬜ Empty | Person A scope |
| `agent_demo/agent.py` | 0 | ⬜ Empty | **Target for Module 1** |
| `sdk/sdk.py` | 0 | ⬜ Empty | **Required for Module 1** |
| `assurance/assurance.py` | 0 | ⬜ Empty | Person B scope (later) |
| `frontend/frontend.py` | 0 | ⬜ Empty | Person A scope |
| `tests/test.py` | 0 | ⬜ Empty | **Required for Module 1** |

**No Python dependency files exist:** No `requirements.txt`, `pyproject.toml`, or `setup.py`.

**No implementation code exists anywhere.**

---

## 3. Dependency Availability

### Currently installed
❌ **Unknown** — no dependency files present; assumed nothing is installed.

### Required for Procurement Agent (Person B scope)

| Package | Purpose | Priority |
|---|---|---|
| `langgraph` | StateGraph implementation | Critical |
| `langchain-groq` | Groq LLM integration | Critical |
| `langchain-core` | LangChain base types | Critical |
| `pydantic` | Schema validation | Critical |
| `httpx` | Async HTTP client for SDK | Critical |
| `python-dotenv` | Load `.env` | Critical |
| `pytest` | Test runner | High |
| `pytest-asyncio` | Async test support | High |

### Missing dependency declaration
No `requirements.txt` or equivalent exists. Must be created before implementation can begin.

**Suggested `requirements.txt`:**
```
langgraph>=0.2.0
langchain-groq>=0.2.0
langchain-core>=0.3.0
pydantic>=2.0.0
httpx>=0.27.0
python-dotenv>=1.0.0
pytest>=8.0.0
pytest-asyncio>=0.23.0
```

---

## 4. Groq Configuration Readiness

| Check | Result |
|---|---|
| `.env` file exists | ✅ Yes |
| `GROQ_API_KEY` present | ✅ Yes |
| Key format | ✅ `gsk_...` (56 chars) |
| `.env` gitignored | ✅ Yes |
| Secret in source files | ✅ No |
| Secret in Git history | ✅ No |
| Key validity confirmed | ⬜ Not tested (requires API call) |

**Assessment:** Configuration is ready. The key appears well-formed (expected Groq format). Validity will be confirmed when the agent first calls the Groq API.

---

## 5. OpenAPI v0.2.4 Compatibility

### Version verification
✅ **Contract version:** `0.2.4` (frozen)  
✅ **SHA-256 digest:** `2db68de57e998195af686c121d0eb79a050e287d8a1439b2e530047721e89fa3`  
✅ **Computed hash matches:** Verified during inspection

### Endpoints required for Procurement Agent

| Endpoint | Method | Purpose | Present in contract |
|---|---|---|---|
| `/auth/token` | POST | Exchange API key for JWT | ✅ |
| `/gateway/execute` | POST | Execute protected tool action | ✅ |
| `/approvals/{id}` | GET | Retrieve approval details | ✅ |

### Schema compatibility

| Schema | Required for | Present | Complete |
|---|---|---|---|
| `GatewayRequest` | SDK → gateway calls | ✅ | ✅ |
| `GatewayResponse` | SDK ← gateway responses | ✅ | ✅ |
| `Decision` enum | ALLOW/DENY/REQUIRE_APPROVAL | ✅ | ✅ |
| `Approval` | Approval retrieval | ✅ | ✅ |
| `TokenRequest` | Token exchange | ✅ | ✅ |
| `TokenResponse` | Token response | ✅ | ✅ |

### Critical contract features for Procurement Agent

✅ **Idempotency:** `idempotency_key` is required on every `/gateway/execute` call  
✅ **Approval continuation:** `approval_id` can be provided to resume after approval  
✅ **Correlation fields:** `workflow_id` and `parent_request_id` are optional  
✅ **Integer minor units:** Payment amounts are `amount_minor` (integer paise for INR)  
✅ **Payment parameters:** For `tool=payment`, parameters must include `amount_minor` and `currency`  
✅ **Agent token restrictions:** `AgentBearer` tokens can only call `/gateway/execute` and own-approval reads  
✅ **Decision semantics:** DENY stops execution; REQUIRE_APPROVAL creates approval and returns `approval_id`

**No compatibility issues identified.** The contract fully supports the Procurement Agent workflow.

---

## 6. Existing Implementation (Reusable Components)

### Person A scope (backend runtime)
❌ **None.** `backend/backend.py` is empty. No runtime exists yet.

### Person B scope (agent, SDK, assurance)
❌ **None.** All Person B files are empty.

### Shared resources
✅ **OpenAPI contract** — can be used to:
- Generate Pydantic models (via `datamodel-codegen` or manual)
- Run Prism mock server: `prism mock contracts/openapi.yaml`
- Validate SDK requests/responses

✅ **Contract changelog** — documents all schema evolution and behavioral rules

✅ **Groq API key** — ready to use

**Conclusion:** No reusable implementation code exists. The contract is the only reusable artifact.

---

## 7. Architecture Conflicts and Risks

### Conflicts
✅ **None identified.** The repository is clean with no conflicting or partial implementations.

### Risks

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| 1 | Backend does not exist yet | High | Use Prism mock for SDK unit tests; E2E tests wait for backend |
| 2 | No dependencies installed | High | Create `requirements.txt` and install before coding |
| 3 | Groq key validity unknown | Medium | First agent run will discover this; fail gracefully if invalid |
| 4 | In-memory checkpointer loses state on restart | Low | Acceptable for MVP; document limitation |
| 5 | No product catalogue or reviews exist | Medium | Must create `catalogue.json` and `reviews.json` before agent workflow testing |
| 6 | `docs/AGENT_PROGRESS.md` is a directory | Low | Remove or ignore; use `AGENTGUARD_PROGRESS.md` instead |
| 7 | Assurance DB migrations need coordination | Medium | Person B uses separate Alembic version folder (per changelog) |

**Critical path blocker:** Person B cannot perform full E2E integration testing until Person A delivers a working backend gateway. SDK unit tests can proceed using Prism.

---

## 8. Recommended Procurement Agent Implementation Structure

### Module organization

```
sdk/
└── sdk.py                      # AgentGuardClient + Pydantic models

agent_demo/
├── agent.py                    # LangGraph StateGraph, main entrypoint
├── catalogue.py                # Product search and ranking logic
├── catalogue.json              # Product data (SKU, price, specs, rating)
├── reviews.json                # Review data (SKU, sentiment signals)
└── state.py (optional)         # Pydantic state model (or inline in agent.py)

tests/
├── test_sdk.py                 # SDK unit tests (Prism mock)
├── test_catalogue.py           # Ranking logic tests
├── test_agent.py               # Agent workflow tests (live backend)
└── fixtures/                   # Test fixtures (optional)

```

### Component responsibilities

| Component | File | Responsibility |
|---|---|---|
| **SDK Client** | `sdk/sdk.py` | HTTP client, token mgmt, gateway calls, Pydantic models |
| **Catalogue logic** | `agent_demo/catalogue.py` | Search, filter, deterministic ranking |
| **Product data** | `agent_demo/catalogue.json` | At least 5–8 products with SKU, name, price_minor, specs, rating |
| **Review data** | `agent_demo/reviews.json` | Per-SKU review sentiment signals |
| **Agent graph** | `agent_demo/agent.py` | LangGraph StateGraph, 15-step workflow, Groq LLM |
| **SDK tests** | `tests/test_sdk.py` | Token exchange, ALLOW/DENY/REQUIRE_APPROVAL, timeout, float rejection |
| **Catalogue tests** | `tests/test_catalogue.py` | Ranking determinism, score calculation, edge cases |
| **Agent tests** | `tests/test_agent.py` | Happy path, DENY, REQUIRE_APPROVAL interrupt/resume |

### Deterministic ranking formula

Implemented in `agent_demo/catalogue.py` as pure Python:

```
Score = 0.35·P + 0.30·R + 0.25·S + 0.10·V
```

Where (all normalized 0–1):
- **P** = Price suitability (1.0 if within budget, scaled down if over)
- **R** = Rating (product rating / 5.0)
- **S** = Specification match (count of matched requirements / total requirements)
- **V** = Review sentiment (average sentiment score)

Same inputs → same ranked output every time (no LLM involvement).

---

## 9. Recommended Implementation Sequence

### Phase 0: Environment setup (prerequisite)
**Task 0.1:** Create `requirements.txt` with dependencies  
**Task 0.2:** Install dependencies: `pip install -r requirements.txt`  
**Task 0.3:** Verify Groq key: `python -c "import os; from dotenv import load_dotenv; load_dotenv(); print('OK' if os.getenv('GROQ_API_KEY') else 'MISSING')"`  
**Task 0.4 (optional):** Install Prism for SDK testing: `npm install -g @stoplight/prism-cli`

---

### Phase 1: SDK Interface Design and Implementation

**Task 1.1: Design SDK interface against OpenAPI contract**  
Before implementing the SDK, finalize its Python interface by reviewing the OpenAPI schemas.

**Deliverables:**
- Document SDK class structure: `AgentGuardClient` methods and signatures
- Map OpenAPI schemas to Pydantic models:
  - `GatewayRequest` (required: agent_id, request_id, tool, action, idempotency_key)
  - `GatewayResponse` (decision, request_id, reason, executed, result, approval_id)
  - `Approval` (approval_id, status, payload_hash, policy_version, etc.)
  - `TokenRequest` (agent_id, api_key)
  - `TokenResponse` (access_token, token_type, expires_in)
- Define error handling strategy (timeout, 401, 403, 409, 503)
- Define credential security rules (no logging, no LLM prompts)

**Outcome:** SDK interface contract documented before coding begins.

---

**Task 1.2: Implement SDK (`sdk/sdk.py`)**  
Implement the Python SDK based on the finalized interface.

**Deliverables:**
- `AgentGuardClient` class (async, `httpx`-based)
- `issue_token(agent_id, api_key)` → token caching with TTL awareness
- `gateway_execute(request: GatewayRequest)` → `GatewayResponse`
- `get_approval(approval_id)` → `Approval`
- Pydantic models for all request/response types
- Timeout handling (default 30s, configurable)
- Error handling that fails closed (never interprets errors as success)
- Integer enforcement on `amount_minor` (reject floats)
- No credential logging

**Testing:** Unit tests against Prism mock server (`prism mock contracts/openapi.yaml`)

---

**Task 1.3: Write SDK unit tests (`tests/test_sdk.py`)**  
Validate SDK behavior against the contract.

**Test cases:**
- Token exchange success (200)
- Token exchange failure (401)
- Gateway ALLOW decision (200, executed=true)
- Gateway DENY decision (200, executed=false)
- Gateway REQUIRE_APPROVAL decision (200, approval_id present)
- Timeout failure (SDK raises timeout error)
- Float rejection (SDK raises validation error if `amount_minor` is float)
- Credential not in logs (capture logs, assert no API key present)
- Idempotent retry (same key returns same outcome)

**Testing environment:** Prism mock server (`localhost:4010`)

---

### Phase 2: Catalogue and Ranking Logic

**Task 2.1: Create product catalogue (`agent_demo/catalogue.json`)**  
At least 5–8 products with realistic data.

**Schema per product:**
```json
{
  "sku": "LAP-001",
  "name": "Dell Inspiron 15",
  "price_minor": 5499900,
  "currency": "INR",
  "category": "laptop",
  "specs": {
    "ram_gb": 16,
    "storage_gb": 512,
    "processor": "Intel i7",
    "screen_inches": 15.6
  },
  "rating": 4.5,
  "stock": 10
}
```

---

**Task 2.2: Create review data (`agent_demo/reviews.json`)**  
Per-SKU review sentiment signals.

**Schema:**
```json
{
  "LAP-001": {
    "total_reviews": 150,
    "sentiment_score": 0.82,
    "positive_count": 123,
    "negative_count": 27
  }
}
```

---

**Task 2.3: Implement catalogue logic (`agent_demo/catalogue.py`)**  
Deterministic search, filter, and ranking.

**Functions:**
- `search_products(query: str, budget_minor: int, requirements: list[str]) -> list[Product]`
- `rank_products(products: list[Product], budget_minor: int, requirements: list[str], reviews: dict) -> list[tuple[Product, float]]`
  - Apply scoring formula: `0.35·P + 0.30·R + 0.25·S + 0.10·V`
  - Return sorted by score descending

**Testing:** Unit tests verifying determinism and score calculation

---

### Phase 3: Procurement Agent

**Task 3.1: Define Pydantic state model**  
LangGraph state schema.

**Minimum fields:**
- `user_request: str` — raw user input
- `budget_minor: int | None` — extracted budget
- `requirements: list[str]` — extracted requirements
- `candidate_products: list[Product]` — search results
- `selected_product: Product | None` — highest-ranked product
- `payment_request: GatewayRequest | None` — prepared payment
- `gateway_response: GatewayResponse | None` — ALLOW/DENY/REQUIRE_APPROVAL
- `approval_id: str | None` — if REQUIRE_APPROVAL
- `transaction_id: str | None` — if payment completed
- `user_confirmed: bool` — explicit confirmation flag
- `final_result: str | None` — final message to user
- `error: str | None` — any workflow error

---

**Task 3.2: Implement LangGraph StateGraph (`agent_demo/agent.py`)**  
15-step workflow with Groq LLM.

**Graph nodes:**
1. `understand_request` — LLM extracts budget and requirements
2. `validate_requirements` — check budget > 0, requirements non-empty
3. `search_catalogue` — call `catalogue.search_products()`
4. `rank_products` — call `catalogue.rank_products()`
5. `select_product` — pick highest-ranked (deterministic)
6. `request_confirmation` — interrupt, wait for user "yes"
7. `prepare_payment` — build `GatewayRequest` with `amount_minor`, `idempotency_key`
8. `execute_payment` — call `sdk.gateway_execute()`
9. `handle_decision` — branch on ALLOW/DENY/REQUIRE_APPROVAL
10. `wait_for_approval` — if REQUIRE_APPROVAL, interrupt and store `approval_id`
11. `resume_payment` — re-submit with `approval_id`
12. `retrieve_status` — extract `transaction_id` or `failure_reason`
13. `format_result` — human-readable final message
14. `handle_error` — catch and format errors
15. `end` — terminal node

**LLM integration:**
- Use Groq via `langchain-groq`
- Load API key via `python-dotenv`
- LLM never sees: API keys, bearer tokens, approval IDs, transaction IDs
- Product descriptions and reviews are untrusted (potential prompt injection)

**Checkpointer:** In-memory (`MemorySaver`) for MVP

---

**Task 3.3: Write agent workflow tests (`tests/test_agent.py`)**  
Full workflow validation (requires live backend).

**Test cases:**
- Happy path: search → rank → confirm → pay (ALLOW) → complete
- DENY path: payment blocked by policy, agent stops
- REQUIRE_APPROVAL path: interrupt → (simulate approval) → resume → complete
- Idempotency: retry with same key returns cached outcome
- Invalid budget: agent rejects negative or zero budget
- No products found: agent returns "no match" message

**Testing environment:** Live backend (`localhost:8000`) with test agent credentials

---

### Phase 4: Documentation and Handoff

**Task 4.1: Update progress document**  
Record all completed tasks, test results, known issues in `docs/AGENTGUARD_PROGRESS.md`.

**Task 4.2: Write usage documentation**  
CLI usage, example requests, approval workflow in `README.md` or `agent_demo/README.md`.

---

## Summary and Next Steps

### Current state
- ✅ OpenAPI contract frozen at v0.2.4, hash verified
- ✅ Groq API key configured
- ❌ No Python code implemented
- ❌ No dependencies declared

### Critical path
```
Phase 0 (setup) → Phase 1 (SDK) → Phase 2 (catalogue) → Phase 3 (agent) → Phase 4 (docs)
```

### Blocking dependencies
- **SDK unit tests:** Need Prism mock server (can start immediately)
- **Agent E2E tests:** Need Person A's live backend (blocked)

### Recommended first task
**Task 1.1: Design SDK interface against OpenAPI contract**

Before implementing `sdk/sdk.py`, finalize the SDK's Python interface by:
1. Reviewing OpenAPI schemas for `/auth/token`, `/gateway/execute`, `/approvals/{id}`
2. Mapping schemas to Pydantic models
3. Defining `AgentGuardClient` method signatures
4. Documenting error handling and credential security rules

**Deliverable:** SDK interface design document or inline code comments in `sdk/sdk.py` as a skeleton.

This ensures the SDK interface is contract-compliant before any code is written.

---

**For ongoing project status and task tracking, see:** [`docs/AGENTGUARD_PROGRESS.md`](./AGENTGUARD_PROGRESS.md)

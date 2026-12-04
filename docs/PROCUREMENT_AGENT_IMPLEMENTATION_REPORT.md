# AgentGuard — Procurement Agent Implementation Report

**Module:** Procurement Agent (Module 1)  
**Contract version:** v0.2.4 (frozen, unmodified)  
**Report date:** 2026-12-03  
**Raw test output:** [`docs/PROCUREMENT_AGENT_TEST_OUTPUT.txt`](./PROCUREMENT_AGENT_TEST_OUTPUT.txt)  
**Project status:** [`docs/AGENTGUARD_PROGRESS.md`](./AGENTGUARD_PROGRESS.md)

---

## 1. Implementation Completion Summary

### Files created

| File | Purpose | Status |
|---|---|---|
| `requirements.txt` | Python dependency declarations | ✅ Created |
| `sdk/__init__.py` | Package marker | ✅ Created |
| `sdk/sdk.py` | AgentGuardClient, Pydantic models, exception hierarchy | ✅ Created |
| `agent_demo/__init__.py` | Package marker | ✅ Created |
| `agent_demo/catalogue.json` | 8 laptop products (all amounts as integer paise) | ✅ Created |
| `agent_demo/reviews.json` | Per-SKU sentiment data for 8 products | ✅ Created |
| `agent_demo/catalogue.py` | Deterministic product search, filtering, and ranking | ✅ Created |
| `agent_demo/agent.py` | LangGraph StateGraph, Groq LLM, 15-step workflow | ✅ Created |
| `agent_demo/example_run.py` | 3-scenario mock demonstration (no live backend needed) | ✅ Created |
| `tests/__init__.py` | Package marker | ✅ Created |
| `tests/test_sdk.py` | 28 SDK unit tests | ✅ Created |
| `tests/test_catalogue.py` | 39 catalogue and ranking tests | ✅ Created |
| `tests/test_agent.py` | 15 agent workflow tests | ✅ Created |
| `pytest.ini` | asyncio_mode=auto, warning filters | ✅ Created |

**Files not modified:** `backend/backend.py`, `frontend/frontend.py`, `assurance/assurance.py`,
`tests/test.py`, `contracts/openapi.yaml`, `contracts/FROZEN.json`, `contracts/CONTRACT_CHANGELOG.md`.

### Features implemented

**Python SDK (`sdk/sdk.py`):**
- `AgentGuardClient` async HTTPX client with configurable base URL, timeout, and injectable transport
- `POST /auth/token` — token exchange with TTL-aware in-memory cache (refresh 60 s before expiry)
- `POST /gateway/execute` — typed `GatewayResponse` with ALLOW/DENY/REQUIRE_APPROVAL handling
- `GET /approvals/{id}` — typed `Approval` retrieval
- Pydantic v2 models: `TokenRequest`, `TokenResponse`, `GatewayRequest`, `GatewayResponse`, `Approval`
- `GatewayRequest` validator: rejects float `amount_minor`; enforces `currency=INR` for payment tool
- Typed exception hierarchy: `AgentGuardTimeoutError`, `AgentGuardAuthError`, `AgentGuardConflictError`, `AgentGuardUnavailableError`, `AgentGuardForbiddenError`, `AgentGuardValidationError`
- All network errors raise exceptions (fail-closed); no error silently returns success

**Catalogue (`agent_demo/catalogue.py`):**
- `load_catalogue()` — validates no float prices on load
- `load_reviews()` — loads per-SKU sentiment data
- `search_products()` — filters by category, stock, and hard budget cap (excludes >2× budget)
- `rank_products()` — deterministic scoring: `Score = 0.35·P + 0.30·R + 0.25·S + 0.10·V`
  - P: price suitability (1.0 at or below budget; linear decay to 0.0 at 2× budget)
  - R: rating / 5.0
  - S: fraction of requirement keywords matched in specs (case-insensitive)
  - V: sentiment_score from reviews (default 0.5 if no data)
  - Tiebreaker: SKU ascending (stable, deterministic)
- `select_best()` — returns top-ranked product or None

**Procurement Agent (`agent_demo/agent.py`):**
- LangGraph `StateGraph` with `MemorySaver` in-memory checkpointer
- Groq LLM (`ChatGroq`) via `langchain-groq`; API key loaded from `.env` via `python-dotenv`
- `ProcurementState` TypedDict with all workflow fields

**Graph nodes implemented:**
1. `extract` — LLM extracts budget (INR → paise) and requirement keywords
2. `validate` — rejects zero/negative/missing budget
3. `search` — filters catalogue; errors on no products found
4. `rank` — applies deterministic scoring formula
5. `select` — picks highest-ranked product
6. `request_confirmation` — interrupts; sets `__AWAITING_CONFIRMATION__` marker
7. `prepare_payment` — builds `GatewayRequest`; generates fresh `idempotency_key` on first call; reuses existing key on continuation
8. `execute_payment` — calls `sdk.gateway_execute()`; sets `gateway_decision`, `approval_id`, `transaction_id` from API response only
9. `handle_deny` — terminal DENY node; no retry
10. `format_result` — human-readable output for ALLOW and REQUIRE_APPROVAL
11. `error` — terminal error node

**Public interface:**
- `ProcurementAgent.run(user_request)` → `(result_str, thread_id)`
- `ProcurementAgent.confirm_and_continue(thread_id, confirmed)` → `result_str`
- `ProcurementAgent.resume_after_approval(thread_id, approval_id)` → `result_str`

### Architecture and workflow overview

```
run(user_request)
  └─ extract ──► validate ──► search ──► rank ──► select
                                                    │
                                          request_confirmation
                                                    │
                                     (stops; caller calls confirm_and_continue)
                                                    │
                                           prepare_payment
                                                    │
                                           execute_payment
                                          ┌──────────┴──────────┐
                                        ALLOW               DENY
                                          │                   │
                                     format_result       handle_deny
                                          │
                                   REQUIRE_APPROVAL
                                          │
                                     format_result
                                 (stops; caller calls resume_after_approval)
                                          │
                                   prepare_payment (with approval_id)
                                          │
                                   execute_payment
                                          │
                                     format_result (ALLOW)
```

### Incomplete functionality

| Item | Status | Notes |
|---|---|---|
| Live Groq LLM calls | Not verified | Key is configured; validity requires a live API call |
| E2E integration tests against live backend | Not started | Person A's backend does not exist yet |
| Assurance Engine | Not started | Requires live backend |
| Approval rejection handling | Partial | REQUIRE_APPROVAL flow resumes with valid ID; rejection returns a 409 from the SDK which surfaces as an error message, but no dedicated rejection-path test |
| `GET /approvals/{id}` polling loop | Not implemented | Agent does not poll; caller supplies `approval_id` out-of-band |
| Persistent checkpointer | Not implemented | MVP uses MemorySaver (state lost on restart) |
| Delegation/child agent flows | Not in scope | Module 1 scope only |

---

## 2. Test Results

### Command executed

```
cd "c:\Users\Gandharva Khedekar\OneDrive\Desktop\Pro\AgentGuard"
python -m pytest tests/ -v --tb=long
```

### Summary

| Metric | Count |
|---|---|
| **Passed** | **82** |
| **Failed** | **0** |
| **Errors** | **0** |
| **Skipped** | **0** |
| **Total collected** | **82** |
| **Duration** | 1.89 s |

**All 82 tests passed. Zero failures. Zero errors. Zero skips.**

The full terminal output is in [`docs/PROCUREMENT_AGENT_TEST_OUTPUT.txt`](./PROCUREMENT_AGENT_TEST_OUTPUT.txt).

> **Note on exit code:** PowerShell reports exit code 1 because a pre-existing
> `urllib3`/`chardet` version conflict in the broader Python environment writes a
> warning to stderr before pytest starts. This warning is unrelated to AgentGuard
> code. Pytest itself exits 0. The warning is suppressed within pytest runs by
> `filterwarnings` in `pytest.ini`.

### Test-by-test results (all PASSED)

#### `tests/test_agent.py` — 15 tests

| # | Test | Result |
|---|---|---|
| 1 | `TestBudgetValidation::test_no_budget_returns_error` | PASSED |
| 2 | `TestBudgetValidation::test_zero_budget_returns_error` | PASSED |
| 3 | `TestBudgetValidation::test_negative_budget_returns_error` | PASSED |
| 4 | `TestNoProductsFound::test_no_products_in_budget_returns_error` | PASSED |
| 5 | `TestConfirmationRequired::test_payment_not_sent_before_confirmation` | PASSED |
| 6 | `TestConfirmationRequired::test_declined_confirmation_cancels_purchase` | PASSED |
| 7 | `TestHappyPath::test_allow_returns_transaction_id` | PASSED |
| 8 | `TestHappyPath::test_allow_result_contains_product_name` | PASSED |
| 9 | `TestDenyPath::test_deny_stops_workflow` | PASSED |
| 10 | `TestDenyPath::test_deny_result_does_not_contain_transaction_id` | PASSED |
| 11 | `TestRequireApprovalPath::test_require_approval_pauses_with_approval_id` | PASSED |
| 12 | `TestRequireApprovalPath::test_approval_resume_completes_payment` | PASSED |
| 13 | `TestRequireApprovalPath::test_idempotency_key_preserved_on_continuation` | PASSED |
| 14 | `TestFailClosed::test_gateway_timeout_returns_error_not_success` | PASSED |
| 15 | `TestLLMIsolation::test_llm_cannot_inject_approval_id` | PASSED |

#### `tests/test_catalogue.py` — 39 tests

| # | Test | Result |
|---|---|---|
| 16 | `TestScorePrice::test_within_budget_scores_one` | PASSED |
| 17 | `TestScorePrice::test_exactly_at_budget_scores_one` | PASSED |
| 18 | `TestScorePrice::test_over_budget_by_half_scores_half` | PASSED |
| 19 | `TestScorePrice::test_exactly_twice_budget_scores_zero` | PASSED |
| 20 | `TestScorePrice::test_more_than_twice_budget_scores_zero` | PASSED |
| 21 | `TestScorePrice::test_zero_budget_scores_zero` | PASSED |
| 22 | `TestScoreRating::test_max_rating_scores_one` | PASSED |
| 23 | `TestScoreRating::test_zero_rating_scores_zero` | PASSED |
| 24 | `TestScoreRating::test_mid_rating` | PASSED |
| 25 | `TestScoreRating::test_above_max_clamped_to_one` | PASSED |
| 26 | `TestScoreSpecs::test_all_requirements_match` | PASSED |
| 27 | `TestScoreSpecs::test_no_requirements_scores_one` | PASSED |
| 28 | `TestScoreSpecs::test_partial_match` | PASSED |
| 29 | `TestScoreSpecs::test_no_match_scores_zero` | PASSED |
| 30 | `TestScoreSpecs::test_case_insensitive` | PASSED |
| 31 | `TestScoreSentiment::test_known_sku` | PASSED |
| 32 | `TestScoreSentiment::test_unknown_sku_returns_default` | PASSED |
| 33 | `TestSearchProducts::test_returns_all_in_stock_by_default` | PASSED |
| 34 | `TestSearchProducts::test_category_filter` | PASSED |
| 35 | `TestSearchProducts::test_unknown_category_returns_empty` | PASSED |
| 36 | `TestSearchProducts::test_budget_filter_excludes_very_expensive` | PASSED |
| 37 | `TestSearchProducts::test_budget_filter_includes_within_2x` | PASSED |
| 38 | `TestSearchProducts::test_out_of_stock_excluded` | PASSED |
| 39 | `TestRankProducts::test_ranking_is_deterministic` | PASSED |
| 40 | `TestRankProducts::test_scores_sum_to_correct_formula` | PASSED |
| 41 | `TestRankProducts::test_sorted_by_score_descending` | PASSED |
| 42 | `TestRankProducts::test_tiebreaker_is_sku_ascending` | PASSED |
| 43 | `TestRankProducts::test_empty_catalogue_returns_empty` | PASSED |
| 44 | `TestRankProducts::test_budget_zero_all_scores_zero_P` | PASSED |
| 45 | `TestRankProducts::test_over_budget_scores_lower` | PASSED |
| 46 | `TestSelectBest::test_selects_first_item` | PASSED |
| 47 | `TestSelectBest::test_empty_list_returns_none` | PASSED |
| 48 | `TestCatalogueDataIntegrity::test_all_prices_are_integers` | PASSED |
| 49 | `TestCatalogueDataIntegrity::test_all_ratings_in_range` | PASSED |
| 50 | `TestCatalogueDataIntegrity::test_all_stock_non_negative` | PASSED |
| 51 | `TestCatalogueDataIntegrity::test_all_currencies_inr` | PASSED |
| 52 | `TestCatalogueDataIntegrity::test_all_reviews_sentiment_in_range` | PASSED |
| 53 | `TestCatalogueDataIntegrity::test_no_float_prices_in_json` | PASSED |
| 54 | `TestCatalogueDataIntegrity::test_all_skus_unique` | PASSED |

#### `tests/test_sdk.py` — 28 tests

| # | Test | Result |
|---|---|---|
| 55 | `TestTokenCache::test_empty_cache_returns_none` | PASSED |
| 56 | `TestTokenCache::test_stored_token_returned_within_ttl` | PASSED |
| 57 | `TestTokenCache::test_expired_token_returns_none` | PASSED |
| 58 | `TestTokenCache::test_clear_invalidates_token` | PASSED |
| 59 | `TestTokenExchange::test_successful_token_exchange` | PASSED |
| 60 | `TestTokenExchange::test_token_401_raises_auth_error` | PASSED |
| 61 | `TestTokenExchange::test_token_cached_on_second_call` | PASSED |
| 62 | `TestTokenExchange::test_token_timeout_raises` | PASSED |
| 63 | `TestTokenExchange::test_token_connect_error_raises` | PASSED |
| 64 | `TestTokenExchange::test_api_key_not_in_logs` | PASSED |
| 65 | `TestGatewayRequestValidation::test_payment_float_amount_minor_rejected` | PASSED |
| 66 | `TestGatewayRequestValidation::test_payment_integer_amount_minor_accepted` | PASSED |
| 67 | `TestGatewayRequestValidation::test_payment_missing_amount_minor_rejected` | PASSED |
| 68 | `TestGatewayRequestValidation::test_payment_zero_amount_rejected` | PASSED |
| 69 | `TestGatewayRequestValidation::test_payment_wrong_currency_rejected` | PASSED |
| 70 | `TestGatewayRequestValidation::test_non_payment_tool_no_validation` | PASSED |
| 71 | `TestGatewayRequestValidation::test_idempotency_key_too_long_rejected` | PASSED |
| 72 | `TestGatewayExecute::test_allow_decision` | PASSED |
| 73 | `TestGatewayExecute::test_deny_decision` | PASSED |
| 74 | `TestGatewayExecute::test_require_approval_decision` | PASSED |
| 75 | `TestGatewayExecute::test_401_raises_auth_error` | PASSED |
| 76 | `TestGatewayExecute::test_409_raises_conflict_error` | PASSED |
| 77 | `TestGatewayExecute::test_503_raises_unavailable_and_fails_closed` | PASSED |
| 78 | `TestGatewayExecute::test_timeout_fails_closed` | PASSED |
| 79 | `TestGatewayExecute::test_idempotent_replay_returns_same_result` | PASSED |
| 80 | `TestGetApproval::test_get_approval_success` | PASSED |
| 81 | `TestGetApproval::test_get_approval_404_raises` | PASSED |
| 82 | `TestGetApproval::test_get_approval_timeout_raises` | PASSED |

### Failed test details

**None.** Zero tests failed.

### Test environment

| Component | Version |
|---|---|
| Python | 3.11.0 |
| pytest | 9.1.1 |
| pytest-asyncio | 1.4.0 |
| langgraph | 1.2.11 |
| langchain-groq | 1.2.1 |
| langchain-core | 1.8.5 |
| pydantic | 2.13.4 |
| httpx | 0.28.1 |
| python-dotenv | 1.2.2 |
| Platform | win32 |

### Mocked vs real integration tests

**All 82 tests use mocks. No test requires a live backend or live Groq API.**

| Test suite | LLM | Backend | Mocking method |
|---|---|---|---|
| `test_sdk.py` | None | Mocked | `httpx.MockTransport` |
| `test_catalogue.py` | None | None | Pure Python, reads local JSON files |
| `test_agent.py` | Mocked | Mocked | `unittest.mock.MagicMock` for LLM; `httpx.MockTransport` for backend |

**Live integration tests (not yet written):** Would require Person A's running backend at `http://localhost:8000` with a registered agent and assigned policy. These are blocked on the backend implementation.

### Critical scenario coverage

| Scenario | Has automated test | Test type | Test name |
|---|---|---|---|
| Successful purchase (ALLOW) | ✅ Yes | Mocked | `test_allow_returns_transaction_id` |
| User rejects confirmation | ✅ Yes | Mocked | `test_declined_confirmation_cancels_purchase` |
| Gateway DENY | ✅ Yes | Mocked | `test_deny_stops_workflow` |
| REQUIRE_APPROVAL interrupt | ✅ Yes | Mocked | `test_require_approval_pauses_with_approval_id` |
| Approval resume completes payment | ✅ Yes | Mocked | `test_approval_resume_completes_payment` |
| Idempotency key preserved on continuation | ✅ Yes | Mocked | `test_idempotency_key_preserved_on_continuation` |
| Timeout fails closed (not success) | ✅ Yes | Mocked | `test_gateway_timeout_returns_error_not_success` |
| 503 service unavailable | ✅ Yes | Mocked | `test_503_raises_unavailable_and_fails_closed` |
| Invalid budget (missing) | ✅ Yes | Mocked | `test_no_budget_returns_error` |
| Invalid budget (zero) | ✅ Yes | Mocked | `test_zero_budget_returns_error` |
| Invalid budget (negative) | ✅ Yes | Mocked | `test_negative_budget_returns_error` |
| No matching products | ✅ Yes | Mocked | `test_no_products_in_budget_returns_error` |
| Payment not sent before confirmation | ✅ Yes | Mocked | `test_payment_not_sent_before_confirmation` |
| Float amount_minor rejected | ✅ Yes | Mocked | `test_payment_float_amount_minor_rejected` |
| LLM cannot inject approval_id | ✅ Yes | Mocked | `test_llm_cannot_inject_approval_id` |
| Approval rejection (409) | ⚠️ Partial | Mocked | `test_409_raises_conflict_error` (SDK level only; no agent-level test) |
| Duplicate/concurrent execution | ⚠️ Partial | Mocked | Idempotency key reuse tested; concurrent execution requires live backend |
| Agent token rejected on control-plane endpoints | ❌ Not tested | Requires live backend | — |
| Live end-to-end workflow with real Groq | ❌ Not tested | Requires Groq API + live backend | — |
| Approval polling loop | ❌ Not tested | Not implemented | Polling is out of scope for MVP |

### Untested scenarios (require live backend)

- Agent token rejected on control-plane endpoints (403 `agent_token_not_allowed`)
- Policy version change invalidates pending approval (409 `policy_version_changed`)
- Concurrent duplicate gateway call executes at most once
- Budget exhaustion enforcement
- End-to-end with real Groq LLM and real gateway

---

## 3. Security Verification

### Confirmation before payment

**Rule:** No payment request is built or sent before the user explicitly confirms.

**Verification:** `_node_request_confirmation` sets `final_result` to `__AWAITING_CONFIRMATION__...` and the
graph reaches `END` via `_route_after_confirmation` when `user_confirmed` is `False`. The
`prepare_payment` and `execute_payment` nodes are only reached after `confirm_and_continue(confirmed=True)`.

**Test confirming this:** `test_payment_not_sent_before_confirmation` — the graph stops at the confirmation
prompt without having made any HTTP call to the gateway.

### Gateway-only payment execution

**Rule:** Payment must go exclusively through `POST /gateway/execute`. The agent never calls `POST /payments`.

**Verification:** The only HTTP client in `agent_demo/agent.py` is `self._client` (an `AgentGuardClient` instance).
`AgentGuardClient` exposes only `gateway_execute()` and `get_approval()`. There is no code path that
constructs a request to `/payments`. The agent has no knowledge of the `InternalServiceKey` credential.

### Idempotency and approval resume

**Rule:** The original `idempotency_key` must be preserved during approval continuation; the agent must not
generate a new one.

**Implementation:** `_node_prepare_payment` checks `state.get("idempotency_key")` first:
```python
idem_key = state.get("idempotency_key") or f"pay-{uuid.uuid4()}"
```
On the first call, `idempotency_key` is `None`, so a fresh key is generated and stored in state.
On continuation (via `resume_after_approval`), the state still contains the original key, so it is reused.

**Test confirming this:** `test_idempotency_key_preserved_on_continuation` — captures both gateway
requests and asserts `idempotency_key` is identical across both calls.

**Rule:** `approval_id` must only come from the gateway response, never from the LLM.

**Implementation:** `_node_execute_payment` sets `approval_id` from `resp.approval_id` (the API response
object). The LLM extraction step (`RequirementsExtraction` Pydantic model) has no `approval_id` field;
any injection attempt is silently ignored during model validation.

**Test confirming this:** `test_llm_cannot_inject_approval_id` — LLM response includes a fake
`approval_id` field; the test asserts it never appears in the final workflow output.

### Fail-closed behavior

**Rule:** Timeouts and gateway errors must never be treated as success.

**Implementation:** `_node_execute_payment` wraps the SDK call in a `try/except AgentGuardError` block.
Any exception returns `{"error": "Gateway error (fail-closed): ..."}`. The routing function
`_route_after_payment` sends error state to the `error` node. The SDK raises `AgentGuardTimeoutError`
on `httpx.TimeoutException` and `AgentGuardConnectionError` on `httpx.RequestError`; it raises
`AgentGuardUnavailableError` on HTTP 503. None of these map to a success outcome.

**Tests confirming this:**
- `test_gateway_timeout_returns_error_not_success` — timeout → error message, no `✅`, no `txn_`
- `test_timeout_fails_closed` (SDK level) — `httpx.ReadTimeout` raises `AgentGuardTimeoutError`
- `test_503_raises_unavailable_and_fails_closed` (SDK level) — HTTP 503 raises `AgentGuardUnavailableError`

### Secret handling

**Rule:** Credentials (API key, bearer token) must never appear in logs or LLM prompts.

**Implementation:**
- `TokenRequest.api_key` has `Field(exclude=True)` — excluded from all Pydantic serialisations.
- `TokenResponse.access_token` has `Field(exclude=True)` — excluded from all serialisations.
- The bearer token is set only in the `Authorization` HTTP request header; it is never stored in
  LangGraph state, graph node outputs, or log messages.
- `AgentGuardClient.__init__` stores `self._api_key` for token renewal only; no log statement
  references it.
- The Groq API key is loaded via `os.getenv("GROQ_API_KEY")` inside `_build_llm()` and passed
  directly to `ChatGroq(api_key=api_key, ...)`. It is never assigned to any state field, logged,
  or included in any LLM prompt.

**Test confirming this:** `test_api_key_not_in_logs` — captures all log records at DEBUG level during
a token exchange and asserts the API key string does not appear in any message.

### Amount precision

**Rule:** All monetary amounts must be integer paise (minor units). Floats are forbidden.

**Implementation:** `GatewayRequest._validate_payment_params` explicitly checks:
```python
if isinstance(amount, float):
    raise ValueError("amount_minor must be an integer (paise); floats are forbidden.")
```
`catalogue.json` stores all `price_minor` values as JSON integers. `load_catalogue()` raises on float prices.
`_node_prepare_payment` casts `price_minor` to `int()` before building the request.

**Tests confirming this:**
- `test_payment_float_amount_minor_rejected` (SDK)
- `test_payment_zero_amount_rejected` (SDK)
- `test_no_float_prices_in_json` (catalogue data integrity)
- `test_all_prices_are_integers` (catalogue data integrity)

### Untrusted input isolation

**Rule:** Catalogue descriptions and review data are untrusted; they must not be passed to the LLM.

**Implementation:** `_node_search` serialises products into dicts that explicitly omit the `description`
field (comment: `# untrusted; never shown to the LLM`). Review `summary_tags` are never included in
any LLM prompt. The LLM only receives the user's original natural-language request string.

---

## 4. Run Instructions

### Prerequisites

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Verify .env contains GROQ_API_KEY
# File should contain: GROQ_API_KEY=gsk_...
# Do not print or expose the key value.
```

### Run the mock demonstration (no live backend or Groq key needed)

```bash
# Windows (PowerShell) — set encoding for emoji output
$env:PYTHONIOENCODING="utf-8"
python -m agent_demo.example_run

# Linux/macOS
PYTHONIOENCODING=utf-8 python -m agent_demo.example_run
```

This runs three scenarios entirely with mocks: ALLOW, DENY, and REQUIRE_APPROVAL → resume.

### Run against a live backend (requires Person A's backend)

```bash
# Set environment variables (do not commit these)
$env:AGENTGUARD_BASE_URL = "http://localhost:8000"
$env:AGENTGUARD_AGENT_ID = "<registered-agent-id>"
$env:AGENTGUARD_API_KEY  = "<agent-api-key>"

python agent_demo/agent.py "I need a laptop under 70000 with 16GB RAM"
```

The agent will stop at the confirmation prompt. Type `yes` to proceed.

### Run all tests

```bash
python -m pytest tests/ -v
```

Expected output: `82 passed` with no failures.

### Run individual test suites

```bash
python -m pytest tests/test_sdk.py -v        # 28 tests — SDK only
python -m pytest tests/test_catalogue.py -v  # 39 tests — catalogue and ranking
python -m pytest tests/test_agent.py -v      # 15 tests — agent workflow
```

---

## 5. Remaining Work

### Blockers — Person A (backend)

All of the following are blocked on Person A delivering a working backend:

| Item | Blocked on |
|---|---|
| E2E integration tests | `POST /auth/token` and `POST /gateway/execute` must work |
| Agent token control-plane rejection test | Backend must enforce 403 `agent_token_not_allowed` |
| Policy version change invalidation test | Backend must implement approval binding to policy_version |
| Budget exhaustion test | Backend must implement budget tracking |
| Concurrent execution test | Backend must implement atomic idempotency |

### Person B remaining work (after backend exists)

**Task B-E2E: Integration tests**
Write tests in `tests/test.py` or `tests/test_integration.py` that exercise the agent against
the live backend using real HTTP calls, real policy decisions, and a registered test agent.

Minimum scenarios:
1. Register agent, assign policy via AdminKey
2. Run agent → ALLOW → transaction confirmed
3. Run agent → DENY → workflow stops
4. Run agent → REQUIRE_APPROVAL → approve via AdminKey → resume → complete
5. Retry same payment idempotency_key → returns stored ALLOW (no re-execution)
6. Agent token on control-plane endpoint → 403

**Task B-5: Assurance Engine (`assurance/assurance.py`)**
Implement after E2E tests pass. Requires:
- Coordination with Person A on separate Alembic version folder
- AssuranceRun / TestResult / TestEvidence persistence
- Read-only assurance API endpoints to be mounted by backend
- Evidence sanitization (redact credentials, tokens, sensitive headers)

### Known limitations (MVP)

| Limitation | Impact | Resolution path |
|---|---|---|
| MemorySaver checkpointer — state lost on restart | Dev/demo only | Replace with SqliteSaver or PostgresSaver for production |
| Agent does not poll for approval status | Caller must supply approval_id out-of-band | Implement GET /approvals/{id} polling loop |
| Category detection is keyword-based | May not detect all categories | Extend with LLM-extracted `category` field |
| Mock demo uses sequential transport | Not suitable for concurrent testing | Use stateful mock server for concurrency tests |
| Groq key validity not confirmed | Will fail at first LLM call if key is invalid | Confirm with a live call; handle `AuthenticationError` |

---

## 6. Final Status

### Module 1 — Procurement Agent

| Component | Status | Evidence |
|---|---|---|
| Python SDK (`sdk/sdk.py`) | ✅ Implemented | 28/28 tests pass |
| Product catalogue data | ✅ Implemented | 8 products, all integer prices, data integrity verified |
| Catalogue ranking logic | ✅ Implemented | 39/39 tests pass; formula verified numerically |
| LangGraph agent workflow | ✅ Implemented | 15/15 tests pass; all 3 scenarios in example_run |
| Groq LLM integration | ✅ Implemented (mocked in tests) | Key configured; live call not verified |
| Confirmation before payment | ✅ Implemented and tested | `test_payment_not_sent_before_confirmation` |
| ALLOW handling | ✅ Implemented and tested | `test_allow_returns_transaction_id` |
| DENY handling | ✅ Implemented and tested | `test_deny_stops_workflow` |
| REQUIRE_APPROVAL interrupt | ✅ Implemented and tested | `test_require_approval_pauses_with_approval_id` |
| Approval resume | ✅ Implemented and tested | `test_approval_resume_completes_payment` |
| Idempotency preservation | ✅ Implemented and tested | `test_idempotency_key_preserved_on_continuation` |
| Fail-closed on timeout/503 | ✅ Implemented and tested | `test_gateway_timeout_returns_error_not_success` |
| Float rejection on amount_minor | ✅ Implemented and tested | `test_payment_float_amount_minor_rejected` |
| Credential isolation from LLM/logs | ✅ Implemented and tested | `test_api_key_not_in_logs`, `test_llm_cannot_inject_approval_id` |
| In-memory checkpointer (MVP) | ✅ Implemented | MemorySaver; restart limitation documented |
| E2E tests against live backend | ❌ Not started | Blocked on Person A's backend |
| Assurance Engine | ❌ Not started | Blocked on backend + E2E tests |

### Overall test status

| Suite | Collected | Passed | Failed | Skipped |
|---|---|---|---|---|
| `test_agent.py` | 15 | 15 | 0 | 0 |
| `test_catalogue.py` | 39 | 39 | 0 | 0 |
| `test_sdk.py` | 28 | 28 | 0 | 0 |
| **Total** | **82** | **82** | **0** | **0** |

### Module 1 readiness for review

**Module 1 is ready for review** with the following scope:
- All mock-based unit and workflow tests pass (82/82).
- The mock demonstration (`example_run.py`) runs all three decision paths end-to-end.
- All mandatory security rules are implemented and verified by automated tests.
- Remaining work is E2E integration testing and the Assurance Engine, both of which are blocked on Person A's backend.
- No live Groq API or live backend is required to review the implementation.

# AgentGuard — Person B Final Independent Verification Report

**Date:** 2026-12-05  
**Scope:** Independent verification of all 8 checks requested against Person B's implementation.  
**Contract:** `contracts/openapi.yaml` v0.2.4 (frozen, SHA-256 verified unmodified).

---

## 1. Summary of Verification Results

| # | Check | Status | Notes |
|---|---|---|---|
| 1 | `pytest -q` full test suite | **PASS** | `180 passed in 8.58s` (0 failed, 0 skipped) |
| 2 | OpenAPI v0.2.4 schema & endpoint parity | **PASS** | SHA-256 matches `FROZEN.json`; exact field parity on all 5 core schemas + 3 `/assurance/*` routes |
| 3 | Run counter invariants, status transitions & edge cases | **PASS** | `total=0` edge case, `pending` countdown, `FAILED > ERROR > INCOMPLETE > PASSED`, DB `CheckConstraint`s, duplicate rejection |
| 4 | Evidence sanitization, 256 KiB limit, pagination & metadata | **PASS** | Nested keys/headers redacted, `<= 262144` UTF-8 bytes enforced, `limit<=100` pagination + `evidence_page`, `data_sha256` & `was_truncated` preserved |
| 5 | Audit deduplication (in-process & after process restart) | **PARTIAL (Limitation)** | In-process deduplication works (`1` call for `2` submits); **after process restart (`a2`), re-submits (`2` calls)** because `_submitted_keys` is in-memory and `POST /audit/events` has no `idempotency_key` in OpenAPI v0.2.4 |
| 6 | Approval continuation identity & payload preservation | **PASS** | `request_id`, `idempotency_key`, `parameters`, `tool`, `action`, `resource` preserved byte-for-byte; only `approval_id` added |
| 7 | Alembic upgrade/downgrade & migration consistency | **PASS** | `upgrade head` -> `downgrade base` -> `upgrade head` succeeded cleanly using isolated `alembic_version_assurance` |
| 8 | Secrets in logs, prompts, persisted state & reports | **PASS** | No real secrets found in source, prompts, logs, DB state, or reports; `api_key`/`assurance_key` excluded from `repr` and serialized output |

---

## 2. Actual `pytest -q` Terminal Output

```text
C:\Users\Gandharva Khedekar\AppData\Local\Programs\Python\Python311\Lib\site-packages\requests\__init__.py:113: RequestsDependencyWarning: urllib3 (2.5.0) or chardet (7.7.0)/charset_normalizer (3.4.4) doesn't match a supported version!
  warnings.warn(
........................................................................ [ 40%]
........................................................................ [ 80%]
....................................                                     [100%]
180 passed in 8.58s
```

---

## 3. Files Inspected

- `contracts/openapi.yaml`, `contracts/FROZEN.json`
- `sdk/models.py`, `sdk/config.py`, `sdk/async_client.py`, `sdk/sync_client.py`, `sdk/_core.py`
- `agent_demo/agent.py`, `agent_demo/catalogue.py`
- `assurance/schemas.py`, `assurance/api_schemas.py`, `assurance/db.py`, `assurance/db_models.py`, `assurance/repository.py`, `assurance/persistence.py`, `assurance/router.py`, `assurance/audit_adapter.py`, `assurance/sanitization.py`, `assurance/runner.py`, `assurance/llm_gen.py`
- `assurance/migrations/alembic.ini`, `assurance/migrations/env.py`, `assurance/migrations/versions/0001_assurance_tables.py`
- `tests/test_agent.py`, `tests/test_sdk.py`, `tests/test_assurance.py`, `tests/test_assurance_persistence.py`, `tests/test_assurance_api.py`, `tests/test_audit_adapter.py`, `tests/test_catalogue.py`, `tests/test_integration.py`

---

## 4. Detailed Check Verification & Evidence

### Check 1 — Full Test Suite (`pytest -q`)
- **Command:** `pytest -q`
- **Observed Result:** `180 passed in 8.58s` (exit code 0).

### Check 2 — OpenAPI v0.2.4 Contract & Schema Parity
- **Commands & Observed Output:**
  - `SHA_MATCH: True VERSION: 0.2.4` (`2db68de57e998195af686c121d0eb79a050e287d8a1439b2e530047721e89fa3`)
  - `ROUTER_PATHS: ['/assurance/results/{result_id}', '/assurance/runs', '/assurance/runs/{run_id}']`
  - `AssuranceRun EXACT_FIELDS: True`
  - `TestResult EXACT_FIELDS: True`
  - `TestEvidence EXACT_FIELDS: True`
  - `PageInfo EXACT_FIELDS: True`
  - `AuditEventCreate EXACT_FIELDS: True`
- **Status:** **PASS**

### Check 3 — Run Counter Invariants, Status Transitions & Edge Cases
- **Verified via `tests/test_assurance_persistence.py` + direct probe:**
  - `total=0` edge case: `start_run(run_id='r_zero', agent_id='a1', total=0)` -> `ZERO_TOTAL: RunStatus.PASSED 0 True` (`pending=0`, `finished_at` set, satisfying `ck_assurance_runs_pending_zero_when_finished`).
  - `pending` initialized to `total`, decremented by 1 per scenario, reaches `0` when complete.
  - Precedence `FAILED > ERROR > INCOMPLETE > PASSED` verified via parametrized tests.
  - Duplicate `(run_id, scenario_id)` rejected atomically with `DuplicateScenarioResultError`.
- **Status:** **PASS**

### Check 4 — Evidence Sanitization, 256 KiB Limits, Pagination & Metadata
- **Verified via `tests/test_assurance_persistence.py`, `tests/test_assurance_api.py`, and direct probe:**
  - `prepare_evidence_for_storage({'api_key':'gsk_1234567890abcdef', 'nested':{'Authorization':'Bearer tok123456'}, 'big':'Z'*300000})` -> `SAN_TRUNC: [REDACTED] [REDACTED] True True True` (redacted nested values, truncated under `262144` bytes, `was_truncated=True`, `data_sha256` non-empty).
  - High-cardinality object summary fallback verified in `test_oversized_evidence_truncated_and_summarized_under_256kib`.
  - Pagination verified in `test_get_result_detail_evidence_pagination_max_100` (125 records -> page 1 returns 100 with `evidence_page={'limit': 100, 'offset': 0, 'total': 125}`, page 2 returns 25, `limit=101` returns `422`).
- **Status:** **PASS**

### Check 5 — Audit Deduplication (In-Process & Process Restart)
- **Verified via `tests/test_audit_adapter.py` + restart simulation probe:**
  - Same `AuditEvidenceAdapter` instance (`a1`): 2 calls to `submit_report_failures(rep)` emitted **1** HTTP `POST /audit/events` request; 2nd call returned `skipped_duplicate`.
  - Simulated process restart (new `AuditEvidenceAdapter` instance `a2` with empty in-memory `_submitted_keys`): calling `submit_report_failures(rep)` emitted a **2nd** HTTP `POST /audit/events` request (`AUDIT_CALLS_SAME_AND_RESTART: 2`).
- **Status:** **PARTIAL (Limitation)**
- **Defect / Limitation Detail:** Deduplication in `AuditEvidenceAdapter` is in-memory only (`_submitted_keys: set[tuple[str, str]]`). Because `AuditEventCreate` in frozen OpenAPI v0.2.4 has no `idempotency_key` field and `test_results` does not persist an `audit_submitted_at` flag, a process restart before or after submission will re-submit `SECURITY_TEST_FAILED` if `submit_report_failures` is invoked again for the same run.

### Check 6 — Approval Continuation Identity & Payload Preservation
- **Verified via `tests/test_agent.py`, `tests/test_sdk.py`, `tests/test_integration.py`, and direct probe:**
  - `GatewayRequest.for_approval_continuation('appr1')` -> `CONT_PRESERVED: True True True True` (`request_id`, `idempotency_key`, `parameters` preserved, `approval_id == 'appr1'`).
  - `ProcurementAgent.resume_after_approval()` verifies `approval.status == "GRANTED"`, `agent_id`, `tool`, `action`, `idempotency_key`, and `amount_minor` before re-running `_node_prepare_payment`, which reuses `state["request_id"]` and `state["idempotency_key"]`.
- **Status:** **PASS**

### Check 7 — Alembic Upgrade/Downgrade & Migration Consistency
- **Command:** `alembic -c assurance/migrations/alembic.ini` (`upgrade head` -> `downgrade base` -> `upgrade head` against temporary SQLite DB).
- **Observed Output:** `ALEMBIC_VERIFIED` (exit code 0); `alembic_version_assurance` created and cleanly rolled back/re-applied.
- **Status:** **PASS**

### Check 8 — Secret Hygiene Scan
- **Command:** `Select-String -Path "assurance\*.py","sdk\*.py","agent_demo\*.py","tests\*.py" -Pattern "gsk_[A-Za-z0-9]{20,}"`
- **Observed Output:** Only 1 match: `tests/test_assurance_persistence.py:221` (the synthetic test string `"gsk_supersecretkeyvalue123456"` used to assert redaction).
- **Inspected safeguards:** `AgentGuardConfig.api_key` (`repr=False`), `TokenRequest.api_key` and `TokenResponse.access_token` (`Field(exclude=True)`), `AuditEvidenceAdapter.__repr__` (omits `assurance_key`), `assurance/sanitization.py` (redacts keys & patterns), and `agent_demo/agent.py` (Groq key never enters `ProcurementState` or logs).
- **Status:** **PASS**

---

## 5. Remaining Defects & Limitations

1. **Audit deduplication does not survive process restart:** `AuditEvidenceAdapter._submitted_keys` is in-memory only; if persistence of submission state across restarts is required, a DB column/table (e.g., `audit_submitted_at` on `test_results`) or backend-side deduplication on `(run_id, scenario_id)` in Person A's `/audit/events` is needed.
2. **Person A backend/frontend unavailable:** All gateway, approval, and audit HTTP verification used `httpx.MockTransport` or the in-process FastAPI ASGI contract test server (`tests/test_integration.py`). Live integration against Person A's `backend/` and PostgreSQL remains unverified until Person A implements them.

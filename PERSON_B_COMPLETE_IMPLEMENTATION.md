# AgentGuard — Complete Person B Implementation

Act as a senior Python backend engineer. Complete all remaining Person B work in the existing AgentGuard repository.

## 1. First: Inspect the repository

Before editing anything:

- Inspect the complete project structure and existing implementation.
- Read `contracts/openapi.yaml`, `contracts/FROZEN.json`, and relevant documentation.
- Inspect the Procurement Agent, SDK, Assurance Engine, existing tests, SQLAlchemy configuration and Alembic setup.
- Review existing implementation reports.
- Identify completed, incomplete and broken components.

**Do not assume files or modules are empty. Do not overwrite working implementations or rebuild completed modules.**

## 2. Preserve existing work

The following components are already implemented and must be preserved:

- **Workstream 1:** Procurement Agent using LangGraph, Groq, deterministic catalogue search/ranking and explicit payment confirmation.
- **Workstream 2:** Python SDK with synchronous/asynchronous clients, authentication, gateway execution, approval handling and backward compatibility.
- **Workstream 3:** Assurance Engine with built-in scenarios, LLM-assisted scenario generation, deterministic assertions, evidence sanitization, execution and reporting.

Modify these only when necessary to fix bugs, improve reliability or complete integration.

## 3. Complete remaining workstreams

### Workstream 4 — Assurance Persistence

Implement persistent storage using:

- SQLAlchemy 2.x typed ORM.
- Alembic migrations.
- Pydantic validation.
- Repository and persistence service layers.

Create three tables:

**`assurance_runs`**
- run_id (PK), agent_id, status, suite
- policy_id, policy_version
- started_at, finished_at
- total, passed, failed, errored, blocked, inconclusive, pending

**`test_results`**
- result_id (PK), run_id (FK), scenario_id, title
- expected_decision, actual_decision, outcome
- agent_id, request_id, workflow_id
- failure_reason, duration_ms, created_at

**`test_evidence`**
- evidence_id (PK), result_id (FK), kind, request_id
- data (JSON), created_at
- Internal metadata: data_sha256, was_truncated

Requirements:
- One run has multiple results; one result has multiple evidence records.
- Add appropriate foreign keys, indexes and uniqueness constraints.
- Prevent duplicate scenario results within the same run.
- Use timezone-aware UTC timestamps.
- Preserve all contract-defined statuses and fields.
- Enforce `total = passed + failed + errored + blocked + inconclusive + pending`.
- Initialize pending to total and update counters exactly once per completed scenario.
- Persist results and their evidence atomically.
- Sanitize evidence before persistence.
- Enforce the 256 KiB serialized JSON evidence limit.
- Preserve useful metadata and SHA-256 information when truncating oversized evidence.
- Never silently discard evidence.

Inspect existing database infrastructure first. Reuse existing SQLAlchemy engines, sessions and Base where appropriate. Use the agreed separate Alembic version folder only if compatible with the existing migration configuration. Do not create conflicting migration infrastructure.

### Workstream 5 — Assurance API Integration

Implement a FastAPI-compatible, read-only assurance router for these frozen contract endpoints:

- `GET /assurance/runs`
- `GET /assurance/runs/{run_id}`
- `GET /assurance/results/{result_id}`

Requirements:
- Follow OpenAPI v0.2.4 response schemas exactly.
- Support run pagination using limit and offset.
- Support evidence pagination with a maximum of 100 records per response.
- Return correct pagination metadata.
- Handle unknown IDs and database errors correctly.
- Keep routes, schemas, services and repositories separated.
- Make the router mountable into the main application.
- Do not duplicate authorization or policy enforcement logic.

Do not modify the frozen OpenAPI contract.

### Workstream 6 — Audit Evidence Integration

Implement a separate audit integration adapter using the existing contract.

Requirements:
- Support submission of `SECURITY_TEST_FAILED` events using the defined AssuranceKey authentication mechanism.
- Submit relevant failed security-test events with run ID, scenario ID, outcome and sanitized evidence references.
- Never expose credentials, tokens, API keys or raw secrets.
- Avoid duplicate submissions where supported.
- Handle audit-service failures without losing assurance results.
- Keep audit integration independent of the Assurance Engine.

The adapter must be independently testable with mocked HTTP responses. Do not implement Person A's audit backend.

### Workstream 7 — Testing, Hardening and Integration

**A. Fix existing failures**

The latest reported test baseline is 148 tests: 145 passed and 3 failed.

Investigate:
- `test_approval_resume_completes_payment`
- `test_idempotency_key_preserved_on_continuation`
- `test_resume_sends_approval_id_in_gateway_request`

The reported issue involves a fixture hardcoding an idempotency key while the agent generates a UUID-based key.

Determine the correct fix from the intended contract and implementation. Do not weaken production validation or alter approval security requirements.

**B. Expand SDK tests**

Cover:
- Sync and async clients.
- Environment configuration.
- Strict execution.
- Protocol errors.
- Bounded retries.
- Timeouts and connection failures.
- Invalid responses.

**C. Expand Assurance tests**

Cover:
- Built-in scenarios and deterministic assertions.
- LLM-generated scenario validation.
- Evidence sanitization and size limits.
- Run counters and status precedence.
- Persistence and retrieval.
- Pagination.
- Audit submission and failure handling.

**D. Integration tests**

Test the Procurement Agent, SDK, mock gateway, Assurance Engine, persistence layer and assurance APIs together.

Use mocks or a contract-compatible test server. Person B's tests must run without requiring Person A's live backend.

## 4. Non-negotiable constraints

- Preserve frozen OpenAPI contract v0.2.4 and its SHA-256 freeze record.
- Do not change the contract without explicit team agreement.
- Gateway remains the sole policy enforcement point.
- Agents must never call `/payments` directly.
- Explicit user confirmation is mandatory before payment.
- Preserve original idempotency keys during approval continuation.
- Resume only after valid approval.
- LLMs must never fabricate authorization decisions, approval IDs or transaction IDs.
- Credentials must never enter prompts, graph state, logs or evidence.
- Fail closed for security-sensitive failures.
- Preserve existing SDK import paths and public interfaces.
- Never expose `.env` contents or secrets.

## 5. Execution instructions

- Work in the existing repository.
- Implement incrementally in the order: Workstream 7A stabilization, Workstream 4, Workstream 5, Workstream 6, then remaining Workstream 7 tests.
- Run relevant tests after each major change.
- Do not stop after writing code; run the tests and verify the implementation.
- Do not make unrelated refactors.
- Document any genuine blocker rather than inventing infrastructure or silently skipping work.

## 6. Final deliverable

Create one Markdown file named:

`PERSON_B_IMPLEMENTATION_COMPLETION_REPORT.md`

Include:

1. Implementation completion summary for each workstream.
2. Files created and modified.
3. Database schema and migration details.
4. API implementation details.
5. Audit adapter details.
6. Test results: total, passed, failed and skipped.
7. Previously failing tests and their resolution.
8. Exact commands used to run tests.
9. Remaining limitations or blockers.
10. Confirmation that the frozen contract and existing functionality were preserved.

**Completion criterion:** All Person B components must be implemented, integrated and independently testable. Report actual test results; never claim success for unverified functionality.
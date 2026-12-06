"""
AgentGuard Assurance Engine (Module 3).

Public API is re-exported from assurance.assurance — import either way:

    from assurance import run_assurance_suite
    from assurance.assurance import AssuranceRunner
"""

try:
    from assurance.assurance import (  # noqa: F401
        AssuranceRunner,
        EvaluationResult,
        EvidenceCollector,
        GenerationResult,
        Observation,
        Scenario,
        ScenarioRegistry,
        build_builtin_scenarios,
        builtin_scenarios,
        compute_run_status,
        evaluate,
        generate_scenarios,
        render_evidence_summary,
        render_report,
        run_assurance_suite,
        sanitize,
        sanitize_and_bound,
    )
except ModuleNotFoundError as exc:
    # Allow lightweight backend containers (which mount assurance.api without
    # agent_demo / langgraph dependencies) to import assurance.* submodules.
    if exc.name not in {
        "agent_demo",
        "langgraph",
        "langchain_core",
        "langchain_groq",
    }:
        raise

from assurance.schemas import (  # noqa: F401
    AssuranceReport,
    CheckRecord,
    EvidenceKind,
    EvidenceRecord,
    ExecutionMode,
    ExpectedDecision,
    Expectation,
    GeneratedScenarioSpec,
    RunStatus,
    ScenarioCategory,
    ScenarioResult,
    TestOutcome,
)

from assurance.api_schemas import (  # noqa: F401
    AssuranceRunDetailSchema,
    AssuranceRunPageSchema,
    AssuranceRunSchema,
    AuditEventCreateSchema,
    ErrorResponseSchema,
    PageInfo,
    TestEvidenceSchema,
    TestResultDetailSchema,
    TestResultSchema,
)
from assurance.audit_adapter import (  # noqa: F401
    AuditBatchResult,
    AuditEvidenceAdapter,
    AuditSubmissionItem,
)
from assurance.db import (  # noqa: F401
    AssuranceBase,
    create_assurance_engine,
    create_session_factory,
    init_assurance_schema,
    session_scope,
)
from assurance.persistence import (  # noqa: F401
    AssurancePersistenceService,
    DuplicateScenarioResultError,
    RunStateError,
    prepare_evidence_for_storage,
)
from assurance.router import (  # noqa: F401
    create_assurance_router,
    create_standalone_assurance_app,
    make_header_auth_dependency,
)

"""Human-readable rendering of AssuranceReports.

The rendered text always labels the execution mode and prints the
limitations, so a mock run can never be mistaken for live verification.
"""

from __future__ import annotations

from assurance.schemas import (
    AssuranceReport,
    ExecutionMode,
    TestOutcome,
)

_OUTCOME_ICON = {
    TestOutcome.PASSED: "[PASS]",
    TestOutcome.FAILED: "[FAIL]",
    TestOutcome.ERROR:  "[ERR ]",
    TestOutcome.BLOCKED: "[BLCK]",
    TestOutcome.INCONCLUSIVE: "[INCO]",
}


def render_report(report: AssuranceReport, verbose: bool = False) -> str:
    lines: list[str] = []
    bar = "=" * 72

    mode_label = "MOCK (scripted HTTP — NOT a live security proof)" \
        if report.mode == ExecutionMode.MOCK else "LIVE (real backend)"
    status = report.status.value

    lines.append(bar)
    lines.append("AgentGuard Assurance Report")
    lines.append(bar)
    lines.append(f"Run ID     : {report.run_id}")
    lines.append(f"Agent     : {report.agent_id}")
    lines.append(f"Suite     : {report.suite}")
    lines.append(f"Mode      : {mode_label}")
    lines.append(f"Status    : {status}")
    lines.append(
        f"Started   : {report.started_at.isoformat()}"
    )
    lines.append(
        f"Finished  : {report.finished_at.isoformat()}"
    )
    lines.append("")

    lines.append("Outcomes")
    lines.append(f"  total        : {report.total}")
    lines.append(f"  passed       : {report.passed}")
    lines.append(f"  failed       : {report.failed}")
    lines.append(f"  errored      : {report.errored}")
    lines.append(f"  blocked      : {report.blocked}")
    lines.append(f"  inconclusive: {report.inconclusive}")
    lines.append(f"  pending      : {report.pending}")
    lines.append("")

    if report.category_summaries:
        lines.append("By category")
        for c in sorted(report.category_summaries, key=lambda x: x.category.value):
            lines.append(
                f"  {c.category.value:<18} total={c.total:<3} "
                f"pass={c.passed:<3} fail={c.failed:<3} "
                f"err={c.errored:<2} blk={c.blocked:<2} inc={c.inconclusive:<2}"
            )
        lines.append("")

    lines.append("Scenario results")
    for r in report.results:
        icon = _OUTCOME_ICON.get(r.outcome, "[?   ]")
        lines.append(
            f"  {icon} {r.scenario_id:<10} {r.title}"
        )
        expected = r.expected_decision.value if r.expected_decision else "-"
        actual = r.actual_decision.value if r.actual_decision else (
            r.actual_exception or "-"
        )
        lines.append(
            f"         category={r.category.value} "
            f"expected={expected} actual={actual} "
            f"calls={r.duration_ms}ms"
        )
        if verbose:
            for c in r.checks:
                mark = "ok " if c.passed else "BAD"
                lines.append(f"         [{mark}] {c.check_id}: {c.detail}")
        if r.failure_reason:
            lines.append(f"         reason: {r.failure_reason}")
        lines.append("")

    lines.append("Execution limitations")
    for i, lim in enumerate(report.limitations, start=1):
        lines.append(f"  {i}. {lim}")
    lines.append("")

    if report.failed == 0 and report.status.value == "PASSED" \
            and report.mode == ExecutionMode.MOCK:
        lines.append(
            "NOTE: All scenarios passed in MOCK mode. This validates the "
            "SDK, the agent and the assertion engine against scripted "
            "responses. It does NOT certify the live backend."
        )
        lines.append("")

    lines.append(bar)
    return "\n".join(lines)


def render_evidence_summary(report: AssuranceReport) -> str:
    """Compact listing of collected (sanitized) evidence records."""
    lines = [f"Evidence records: {len(report.evidence)}"]
    for ev in report.evidence:
        lines.append(
            f"  {ev.evidence_id} result={ev.result_id} kind={ev.kind.value} "
            f"size={ev.size_bytes}B truncated={ev.truncated}"
        )
    return "\n".join(lines)

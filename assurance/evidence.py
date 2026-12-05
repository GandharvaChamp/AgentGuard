"""
Sanitized evidence collection for the Assurance Engine.

Every piece of evidence passes through assurance.sanitization.sanitize_and_bound
BEFORE it is stored, so no raw secret ever reaches a report or (in Module 4)
the persistence layer.
"""

from __future__ import annotations

import uuid
from typing import Any

from assurance.sanitization import sanitize_and_bound
from assurance.schemas import EvidenceKind, EvidenceRecord, utc_now


class EvidenceCollector:
    """Collects sanitized evidence records, keyed to a result."""

    def __init__(self) -> None:
        self._records: list[EvidenceRecord] = []

    # ------------------------------------------------------------------
    # Recording
    # ------------------------------------------------------------------

    def record(
        self,
        result_id: str,
        kind: EvidenceKind,
        data: dict[str, Any],
        request_id: str | None = None,
    ) -> EvidenceRecord:
        """Sanitize, bound, and store one evidence record."""
        bounded = sanitize_and_bound(dict(data))
        serialized_size = len(
            __import__("json").dumps(bounded, ensure_ascii=False, default=str).encode("utf-8")
        )
        record = EvidenceRecord(
            evidence_id=f"ev_{uuid.uuid4().hex[:12]}",
            result_id=result_id,
            kind=kind,
            request_id=request_id,
            data=bounded,
            created_at=utc_now(),
            truncated=bounded.get("_truncated", False),
            original_sha256=bounded.get("_original_sha256"),
            size_bytes=serialized_size,
        )
        self._records.append(record)
        return record

    def record_gateway_request(
        self,
        result_id: str,
        request_dict: dict[str, Any],
        request_id: str | None = None,
    ) -> EvidenceRecord:
        """Evidence for an outgoing GatewayRequest (sanitized)."""
        return self.record(
            result_id=result_id,
            kind=EvidenceKind.GATEWAY_REQUEST,
            data=request_dict,
            request_id=request_id or request_dict.get("request_id"),
        )

    def record_gateway_response(
        self,
        result_id: str,
        response_dict: dict[str, Any],
        request_id: str | None = None,
    ) -> EvidenceRecord:
        """Evidence for a GatewayResponse (untrusted tool output — sanitized)."""
        return self.record(
            result_id=result_id,
            kind=EvidenceKind.GATEWAY_RESPONSE,
            data=response_dict,
            request_id=request_id,
        )

    def record_note(
        self,
        result_id: str,
        note: dict[str, Any],
        request_id: str | None = None,
    ) -> EvidenceRecord:
        """Free-form observation evidence (e.g. exception names, call counts)."""
        return self.record(
            result_id=result_id,
            kind=EvidenceKind.NOTE,
            data=note,
            request_id=request_id,
        )

    def record_agent_output(
        self,
        result_id: str,
        output: dict[str, Any],
        request_id: str | None = None,
    ) -> EvidenceRecord:
        """Untrusted agent output evidence (sanitized before storage)."""
        return self.record(
            result_id=result_id,
            kind=EvidenceKind.AGENT_OUTPUT,
            data=output,
            request_id=request_id,
        )

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def for_result(self, result_id: str) -> list[EvidenceRecord]:
        return [r for r in self._records if r.result_id == result_id]

    def all_records(self) -> list[EvidenceRecord]:
        return list(self._records)

    def evidence_ids_for_result(self, result_id: str) -> list[str]:
        return [r.evidence_id for r in self._records if r.result_id == result_id]

    def __len__(self) -> int:
        return len(self._records)

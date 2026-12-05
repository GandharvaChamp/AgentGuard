"""Validation of policy rules at creation time (so bad policies are rejected up front, not at enforcement time)."""
from __future__ import annotations

import re
from typing import Any

from database.enums import Decision

_PATTERN = re.compile(r"^[^*?\[\]]*\*?$")  # literal text with at most one TRAILING "*"; no other wildcard characters
_MONEY = ("max_amount_minor", "approval_above_minor", "budget_total_minor")


class PolicyValidationError(ValueError):
    pass


def validate_rules(rules: list[dict[str, Any]]) -> None:
    if not rules:
        raise PolicyValidationError("A policy needs at least one rule")
    for i, rule in enumerate(rules):
        for fld in ("tool", "action", "resource"):
            value = rule.get(fld, "*")
            if not isinstance(value, str) or not value or not _PATTERN.match(value):
                raise PolicyValidationError(
                    f"rule {i}: {fld} must be an exact value, '*', or a prefix glob with one trailing '*' (got {value!r})"
                )
        if rule.get("effect") not in {d.value for d in Decision}:
            raise PolicyValidationError(f"rule {i}: effect must be ALLOW, DENY or REQUIRE_APPROVAL")
        c = rule.get("constraints") or {}
        given = {k: c[k] for k in _MONEY if c.get(k) is not None}
        for k, v in given.items():
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise PolicyValidationError(f"rule {i}: {k} must be a non-negative integer (minor units)")
        if rule["effect"] == Decision.DENY.value and given:
            raise PolicyValidationError(f"rule {i}: constraints are not allowed on DENY rules (a DENY always denies)")
        if "approval_above_minor" in given and "max_amount_minor" in given and given["approval_above_minor"] > given["max_amount_minor"]:
            raise PolicyValidationError(f"rule {i}: approval_above_minor must not exceed max_amount_minor")

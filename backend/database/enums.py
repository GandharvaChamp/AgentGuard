import enum


class AgentStatus(str, enum.Enum):
    active = "active"
    revoked = "revoked"


class Decision(str, enum.Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"


class ApprovalStatus(str, enum.Enum):
    PENDING = "PENDING"
    GRANTED = "GRANTED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    EXECUTING = "EXECUTING"  # atomically claimed by exactly one continuation
    CONSUMED = "CONSUMED"  # executed successfully
    EXECUTION_FAILED = "EXECUTION_FAILED"  # claimed but the adapter failed; never auto-retried


class IdempotencyState(str, enum.Enum):
    IN_PROGRESS = "IN_PROGRESS"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"  # a stored REQUIRE_APPROVAL outcome; NOT final, an approved continuation resumes it
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class TransactionStatus(str, enum.Enum):
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"

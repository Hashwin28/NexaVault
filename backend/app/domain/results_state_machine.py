"""
Results State Machine & Exact Numeric Domain Layer (ADR-004).

Enforces TWO strictly separate state models:
1. Round Status (`review_rounds.result_status`):
   DRAFT -> UNDER_REVIEW -> APPROVED -> PUBLISHED -> CORRECTED (-> CORRECTED)
   plus UNDER_REVIEW -> DRAFT (comment mandatory) and APPROVED -> DRAFT (reason mandatory).
2. Row Status (`result_entries.row_status`):
   not_started | missing | entered | absent
   plus independent attributes `is_flagged`/`flagged_reason` and `is_withheld`/`withheld_reason`.

Direct writes to `ReviewRound.result_status` are blocked both in the ORM (`@validates` +
ContextVar) and in PostgreSQL (`BEFORE UPDATE` trigger checking transaction-local flag
`nexavault.allow_round_transition`).
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any, Dict, FrozenSet, Iterable, Mapping, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session


QUANT_2DP = Decimal("0.01")


class RoundStatus(str, Enum):
    DRAFT = "DRAFT"
    UNDER_REVIEW = "UNDER_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    CORRECTED = "CORRECTED"


class RoundAction(str, Enum):
    SUBMIT_REVIEW = "SUBMIT_REVIEW"
    RETURN_REVISION = "RETURN_REVISION"
    APPROVE = "APPROVE"
    REVOKE_APPROVAL = "REVOKE_APPROVAL"
    PUBLISH = "PUBLISH"
    CORRECT = "CORRECT"


class RowStatus(str, Enum):
    NOT_STARTED = "not_started"
    MISSING = "missing"
    ENTERED = "entered"
    ABSENT = "absent"


class MarkSource(str, Enum):
    MANUAL = "manual"
    IMPORT = "import"
    CORRECTION = "correction"
    REVIEW_EVAL = "review_eval"
    CLEAR = "clear"
    FLAG = "flag"
    WITHHOLD = "withhold"
    ABSENCE = "absence"
    MIGRATION = "migration"


class MarkAction(str, Enum):
    SET = "SET"
    UPDATE = "UPDATE"
    CLEAR = "CLEAR"
    CORRECT = "CORRECT"
    MARK_ABSENT = "MARK_ABSENT"
    FLAG = "FLAG"
    UNFLAG = "UNFLAG"
    WITHHOLD = "WITHHOLD"
    UNWITHHOLD = "UNWITHHOLD"
    BASELINE = "BASELINE"


VALID_ROUND_STATUSES: FrozenSet[str] = frozenset(s.value for s in RoundStatus)
VALID_ROW_STATUSES: FrozenSet[str] = frozenset(s.value for s in RowStatus)
VALID_MARK_SOURCES: FrozenSet[str] = frozenset(s.value for s in MarkSource)
VALID_MARK_ACTIONS: FrozenSet[str] = frozenset(s.value for s in MarkAction)

# Explicit Round transition table: (from_status, action) -> to_status
ALLOWED_ROUND_TRANSITIONS: Mapping[Tuple[str, str], str] = {
    (RoundStatus.DRAFT.value, RoundAction.SUBMIT_REVIEW.value): RoundStatus.UNDER_REVIEW.value,
    (RoundStatus.UNDER_REVIEW.value, RoundAction.RETURN_REVISION.value): RoundStatus.DRAFT.value,
    (RoundStatus.UNDER_REVIEW.value, RoundAction.APPROVE.value): RoundStatus.APPROVED.value,
    (RoundStatus.APPROVED.value, RoundAction.REVOKE_APPROVAL.value): RoundStatus.DRAFT.value,
    # Backward-compatible action name for returning an approved round back to draft
    (RoundStatus.APPROVED.value, RoundAction.RETURN_REVISION.value): RoundStatus.DRAFT.value,
    (RoundStatus.APPROVED.value, RoundAction.PUBLISH.value): RoundStatus.PUBLISHED.value,
    (RoundStatus.PUBLISHED.value, RoundAction.CORRECT.value): RoundStatus.CORRECTED.value,
    (RoundStatus.CORRECTED.value, RoundAction.CORRECT.value): RoundStatus.CORRECTED.value,
}

# Allowed edge graph for DB-level / ORM-level checks (from_status -> allowed to_statuses)
ALLOWED_ROUND_EDGES: Mapping[str, FrozenSet[str]] = {
    RoundStatus.DRAFT.value: frozenset({RoundStatus.UNDER_REVIEW.value}),
    RoundStatus.UNDER_REVIEW.value: frozenset({RoundStatus.DRAFT.value, RoundStatus.APPROVED.value}),
    RoundStatus.APPROVED.value: frozenset({RoundStatus.DRAFT.value, RoundStatus.PUBLISHED.value}),
    RoundStatus.PUBLISHED.value: frozenset({RoundStatus.CORRECTED.value}),
    RoundStatus.CORRECTED.value: frozenset({RoundStatus.CORRECTED.value}),
}

# ContextVar strictly gates Python-side mutations of ReviewRound.result_status.
_allow_round_status_ctx: ContextVar[bool] = ContextVar("nexavault_allow_round_status_transition", default=False)


class ResultsDomainError(Exception):
    """Structured domain exception carrying a machine-readable error_code."""

    def __init__(
        self,
        http_status: int,
        error_code: str,
        message: str,
        extra: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code
        self.message = message
        self.extra = extra or {}

    def to_detail_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "error_code": self.error_code,
            "message": self.message,
        }
        payload.update(self.extra)
        return payload


def is_round_status_mutation_allowed() -> bool:
    return _allow_round_status_ctx.get()


@contextmanager
def allow_round_status_transition(db: Session):
    """
    Authorizes a single domain-controlled ReviewRound.result_status mutation.
    Sets both the in-process ContextVar (for ORM @validates) and PostgreSQL's
    transaction-local GUC `nexavault.allow_round_transition` (for BEFORE UPDATE trigger).
    """
    tok = _allow_round_status_ctx.set(True)
    is_pg = False
    try:
        bind = db.get_bind()
        is_pg = bind is not None and bind.dialect.name == "postgresql"
    except Exception:
        is_pg = False
    if is_pg:
        db.execute(text("SET LOCAL nexavault.allow_round_transition = 'on'"))
    try:
        yield
    finally:
        _allow_round_status_ctx.reset(tok)


def to_exact_decimal(value: Any, field_name: str = "score") -> Decimal:
    """
    Converts a numeric input (int, str, Decimal, or JSON number) to an exact 2-decimal-place
    Decimal without float binary drift. Rejects NaN, Infinity, booleans, and non-numeric strings.
    """
    if isinstance(value, bool) or value is None:
        raise ResultsDomainError(
            400,
            "INVALID_NUMERIC_VALUE",
            f"Field '{field_name}' must be a valid decimal number.",
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ResultsDomainError(
            400,
            "INVALID_NUMERIC_VALUE",
            f"Field '{field_name}' value '{value}' is not a valid decimal number.",
        )
    if not dec.is_finite():
        raise ResultsDomainError(
            400,
            "INVALID_NUMERIC_VALUE",
            f"Field '{field_name}' must be a finite decimal number.",
        )
    return dec.quantize(QUANT_2DP, rounding=ROUND_HALF_UP)


def to_optional_decimal(value: Any, field_name: str = "score") -> Optional[Decimal]:
    """Distinguishes NULL/empty string from numeric 0."""
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    return to_exact_decimal(value, field_name=field_name)


def validate_score_bounds(value: Decimal, max_score: Decimal, label: str = "score") -> Decimal:
    """Enforces 0.00 <= value <= max_score using exact Decimal comparison."""
    zero = Decimal("0.00")
    if value < zero or value > max_score:
        raise ResultsDomainError(
            400,
            "SCORE_OUT_OF_RANGE",
            f"{label} value {value} is out of range (0.00 to {max_score}).",
            extra={"value": str(value), "min_score": "0.00", "max_score": str(max_score)},
        )
    return value


def compute_server_total(component_values: Iterable[Optional[Decimal]]) -> Optional[Decimal]:
    """Strictly server-side sum of non-null component Decimal scores; returns None if all empty."""
    total = Decimal("0.00")
    saw_value = False
    for val in component_values:
        if val is not None:
            total += val
            saw_value = True
    return total.quantize(QUANT_2DP, rounding=ROUND_HALF_UP) if saw_value else None


def resolve_row_status(
    *,
    is_absent: bool,
    has_components: bool,
    total_active_components: int,
    entered_component_count: int,
    direct_score: Optional[Decimal],
) -> str:
    """Determines persisted RowStatus strictly without mixing round-level labels."""
    if is_absent:
        return RowStatus.ABSENT.value
    if has_components and total_active_components > 0:
        if entered_component_count == 0:
            return RowStatus.NOT_STARTED.value
        if entered_component_count < total_active_components:
            return RowStatus.MISSING.value
        return RowStatus.ENTERED.value
    if direct_score is None:
        return RowStatus.NOT_STARTED.value
    return RowStatus.ENTERED.value


def validate_round_transition(from_status: str, action: str) -> str:
    """Validates (from_status, action) against the state machine and returns target status."""
    src = (from_status or "").upper()
    act = (action or "").upper()
    target = ALLOWED_ROUND_TRANSITIONS.get((src, act))
    if not target:
        raise ResultsDomainError(
            409,
            "INVALID_ROUND_TRANSITION",
            f"Cannot perform action '{act}' when round status is '{src}'.",
            extra={"from_status": src, "action": act},
        )
    return target


def require_draft_for_edit(round_status: str, operation: str = "edit marks") -> None:
    """Rejects mark/component/evaluation edits outside DRAFT."""
    src = (round_status or "").upper()
    if src != RoundStatus.DRAFT.value:
        raise ResultsDomainError(
            409,
            "ROUND_NOT_EDITABLE",
            f"Cannot {operation} while round status is '{src}'. Edits are allowed only in DRAFT.",
            extra={"round_status": src},
        )


def apply_round_status_transition(
    db: Session,
    round_obj: Any,
    action: str,
) -> Tuple[str, str]:
    """
    THE ONLY domain operation permitted to mutate `ReviewRound.result_status`.
    Caller must hold a row lock on `round_obj` (SELECT ... FOR UPDATE) and commit
    the audit/lifecycle records in the same database transaction.
    """
    from_status = (round_obj.result_status or RoundStatus.DRAFT.value).upper()
    to_status = validate_round_transition(from_status, action)
    with allow_round_status_transition(db):
        round_obj.result_status = to_status
    return from_status, to_status


def compute_weighted_contribution_decimal(
    score: Optional[Decimal],
    max_score: Decimal,
    weight: Decimal,
) -> Decimal:
    """Exact Decimal weighted contribution = (score / max_score) * weight."""
    if score is None or max_score <= Decimal("0") or weight <= Decimal("0"):
        return Decimal("0.00")
    return ((score / max_score) * weight).quantize(QUANT_2DP, rounding=ROUND_HALF_UP)


def compute_percentage_decimal(score: Optional[Decimal], max_score: Decimal) -> Decimal:
    if score is None or max_score <= Decimal("0"):
        return Decimal("0.00")
    return ((score / max_score) * Decimal("100")).quantize(QUANT_2DP, rounding=ROUND_HALF_UP)

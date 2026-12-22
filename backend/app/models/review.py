from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship, validates
from sqlalchemy.types import JSON

from app.db.base import Base
from app.domain.results_state_machine import (
    ALLOWED_ROUND_EDGES,
    ResultsDomainError,
    VALID_ROUND_STATUSES,
    is_round_status_mutation_allowed,
)

# Use JSONB if on postgres, else JSON fallback
JSONType = JSON().with_variant(JSONB, "postgresql")


def _reject_append_only_mutation(mapper, connection, target):
    raise RuntimeError(f"Append-only table '{target.__tablename__}' does not allow UPDATE or DELETE.")


class ReviewRound(Base):
    __tablename__ = "review_rounds"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    order_index = Column(Integer, default=1, nullable=False)
    due_date = Column(DateTime(timezone=True), nullable=False)
    max_score = Column(Numeric(8, 2), default=100.0, nullable=False)
    is_open = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    weight = Column(Numeric(5, 2), default=20.0, nullable=True)
    result_status = Column(String(30), default="DRAFT", server_default="DRAFT", nullable=False, index=True)
    submitted_for_review_at = Column(DateTime(timezone=True), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    last_edited_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    review_notes = Column(Text, nullable=True)
    version = Column(Integer, default=1, server_default="1", nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    workspace = relationship("Workspace", back_populates="review_rounds")
    approved_by = relationship("User", foreign_keys=[approved_by_id])
    last_edited_by = relationship("User", foreign_keys=[last_edited_by_id])
    submissions = relationship("Submission", back_populates="round", cascade="all, delete-orphan")
    results = relationship(
        "ResultEntry",
        back_populates="round",
        foreign_keys="[ResultEntry.round_id]",
    )
    components = relationship(
        "AssessmentComponent",
        back_populates="round",
        order_by="AssessmentComponent.order_index",
    )
    publication_snapshot = relationship(
        "ResultPublicationSnapshot",
        back_populates="round",
        uselist=False,
        foreign_keys="[ResultPublicationSnapshot.round_id]",
    )
    lifecycle_events = relationship(
        "RoundLifecycleEvent",
        back_populates="round",
        order_by="RoundLifecycleEvent.id",
        foreign_keys="[RoundLifecycleEvent.round_id]",
    )

    __table_args__ = (
        CheckConstraint("max_score >= 1.0", name="chk_round_max_score_positive"),
        CheckConstraint("weight IS NULL OR (weight >= 0 AND weight <= 100)", name="chk_review_round_weight_range"),
        CheckConstraint(
            "result_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED')",
            name="chk_review_round_result_status_valid",
        ),
        CheckConstraint("version >= 1", name="chk_review_round_version_positive"),
        UniqueConstraint("workspace_id", "id", name="uq_review_round_workspace_id"),
    )

    @validates("result_status")
    def _validate_result_status_mutation(self, key, value):
        new_val = (value or "").upper()
        if new_val not in VALID_ROUND_STATUSES:
            raise ResultsDomainError(
                400,
                "INVALID_ROUND_STATUS",
                f"Invalid round status '{value}'.",
            )
        # Allow initial construction before the object is persisted.
        if self.id is None and "result_status" not in self.__dict__:
            return new_val
        current_val = self.__dict__.get("result_status")
        if current_val is None or current_val == new_val:
            return new_val
        if not is_round_status_mutation_allowed():
            raise ResultsDomainError(
                409,
                "DIRECT_STATUS_WRITE_FORBIDDEN",
                "Direct modification of ReviewRound.result_status is forbidden. Use the domain transition service.",
                extra={"from_status": current_val, "to_status": new_val},
            )
        allowed_targets = ALLOWED_ROUND_EDGES.get(current_val, frozenset())
        if new_val not in allowed_targets:
            raise ResultsDomainError(
                409,
                "INVALID_ROUND_TRANSITION",
                f"Invalid round transition from '{current_val}' to '{new_val}'.",
                extra={"from_status": current_val, "to_status": new_val},
            )
        return new_val

    def __repr__(self):
        return f"<ReviewRound id={self.id} title='{self.title}' max_score={self.max_score} status={self.result_status}>"


class Submission(Base):
    __tablename__ = "submissions"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    project = relationship("Project", back_populates="submissions")
    round = relationship("ReviewRound", back_populates="submissions")
    versions = relationship(
        "SubmissionVersion",
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="SubmissionVersion.version_number",
    )

    __table_args__ = (
        UniqueConstraint("project_id", "round_id", name="uq_project_round_submission"),
    )

    def __repr__(self):
        return f"<Submission id={self.id} project_id={self.project_id} round_id={self.round_id}>"


class SubmissionVersion(Base):
    __tablename__ = "submission_versions"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    submission_id = Column(Integer, ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, default=1, nullable=False)
    submitted_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(String(50), default="DRAFT", nullable=False)
    notes = Column(Text, nullable=True)
    link = Column(Text, nullable=True)
    github_commit_sha = Column(String(100), nullable=True)
    changelog = Column(Text, nullable=True)
    readiness_checklist = Column(JSONType, nullable=True)
    is_late = Column(Boolean, default=False, nullable=False)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    roster_snapshot = Column(JSONType, default=list, nullable=False)  # [{user_id, full_name, email}]
    claimed_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    submission = relationship("Submission", back_populates="versions")
    submitter = relationship("User", foreign_keys=[submitted_by])
    claimed_by = relationship("User", foreign_keys=[claimed_by_id])
    review = relationship("Review", back_populates="submission_version", uselist=False, cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("submission_id", "version_number", name="uq_submission_version_num"),
        CheckConstraint("version_number >= 1", name="chk_submission_version_positive"),
        CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'IN_REVIEW', 'APPROVED', 'REVISION_REQUESTED', 'WITHDRAWN')",
            name="chk_submission_version_status_valid",
        ),
        Index("ix_submission_versions_status_submitted_id", "status", submitted_at.desc(), id.desc()),
    )

    def __repr__(self):
        return f"<SubmissionVersion id={self.id} submission_id={self.submission_id} v={self.version_number} status={self.status}>"


class Review(Base):
    __tablename__ = "reviews"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    submission_version_id = Column(
        Integer,
        ForeignKey("submission_versions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    status = Column(String(50), default="NEW_SUBMISSION", nullable=False)
    feedback = Column(Text, nullable=True)
    claimed_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    submission_version = relationship("SubmissionVersion", back_populates="review")
    reviewer = relationship("User")
    result_entries = relationship("ResultEntry", back_populates="review")

    __table_args__ = (
        CheckConstraint(
            "status IN ('NEW_SUBMISSION', 'IN_REVIEW', 'COMPLETED', 'APPROVED', 'REVISION_REQUESTED')",
            name="chk_review_status_valid",
        ),
    )


class ResultEntry(Base):
    __tablename__ = "result_entries"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), nullable=False, index=True)
    review_id = Column(Integer, ForeignKey("reviews.id", ondelete="RESTRICT"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False, index=True)
    score = Column(Numeric(8, 2), nullable=True)
    row_status = Column(String(20), default="not_started", server_default="not_started", nullable=False, index=True)
    absent_reason = Column(Text, nullable=True)
    is_flagged = Column(Boolean, default=False, server_default="false", nullable=False)
    flagged_reason = Column(Text, nullable=True)
    is_withheld = Column(Boolean, default=False, server_default="false", nullable=False)
    withheld_reason = Column(Text, nullable=True)
    feedback = Column(Text, nullable=True)
    is_released = Column(Boolean, default=False, nullable=False, index=True)
    released_at = Column(DateTime(timezone=True), nullable=True)
    version = Column(Integer, default=1, server_default="1", nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    review = relationship("Review", back_populates="result_entries")
    student = relationship("User")
    round = relationship("ReviewRound", back_populates="results", foreign_keys=[round_id])
    component_scores = relationship("ComponentScore", back_populates="result_entry")

    __table_args__ = (
        UniqueConstraint("review_id", "student_id", name="uq_review_student_result"),
        UniqueConstraint("round_id", "student_id", name="uq_result_entry_round_student"),
        ForeignKeyConstraint(
            ["workspace_id", "round_id"],
            ["review_rounds.workspace_id", "review_rounds.id"],
            ondelete="RESTRICT",
            name="fk_result_entries_workspace_round",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "student_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="RESTRICT",
            name="fk_result_entries_workspace_membership",
        ),
        CheckConstraint("score IS NULL OR score >= 0", name="chk_result_score_non_negative"),
        CheckConstraint(
            "(released_at IS NULL) OR (score IS NOT NULL) OR (row_status = 'absent')",
            name="chk_result_entries_released_requires_score",
        ),
        CheckConstraint(
            "row_status IN ('not_started', 'missing', 'entered', 'absent')",
            name="chk_result_entry_row_status_valid",
        ),
        CheckConstraint(
            "(row_status != 'entered') OR (score IS NOT NULL)",
            name="chk_result_entry_entered_requires_score",
        ),
        CheckConstraint(
            "(row_status != 'absent') OR (absent_reason IS NOT NULL AND length(trim(absent_reason)) > 0)",
            name="chk_result_entry_absent_requires_reason",
        ),
        CheckConstraint(
            "(NOT is_flagged) OR (flagged_reason IS NOT NULL AND length(trim(flagged_reason)) > 0)",
            name="chk_result_entry_flag_requires_reason",
        ),
        CheckConstraint(
            "(NOT is_withheld) OR (withheld_reason IS NOT NULL AND length(trim(withheld_reason)) > 0)",
            name="chk_result_entry_withhold_requires_reason",
        ),
        CheckConstraint("version >= 1", name="chk_result_entry_version_positive"),
        Index("ix_result_entries_ws_round_status", "workspace_id", "round_id", "row_status"),
    )

    def __repr__(self):
        return f"<ResultEntry id={self.id} student_id={self.student_id} row_status={self.row_status} score={self.score}>"


class ResultCorrection(Base):
    __tablename__ = "result_corrections"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    result_entry_id = Column(Integer, ForeignKey("result_entries.id", ondelete="RESTRICT"), nullable=False, index=True)
    corrected_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    old_score = Column(Numeric(8, 2), nullable=False)
    new_score = Column(Numeric(8, 2), nullable=False)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    result_entry = relationship("ResultEntry", backref="corrections")
    corrected_by = relationship("User")

    __table_args__ = (
        CheckConstraint("old_score >= 0 AND new_score >= 0", name="chk_result_correction_scores_non_negative"),
        CheckConstraint("length(trim(reason)) > 0", name="chk_result_correction_reason_required"),
    )

    def __repr__(self):
        return f"<ResultCorrection id={self.id} result_entry_id={self.result_entry_id} old={self.old_score} new={self.new_score}>"


class AssessmentComponent(Base):
    __tablename__ = "assessment_components"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False, index=True)
    name = Column(String(150), nullable=False)
    max_score = Column(Numeric(8, 2), nullable=False)
    assessment_type = Column(String(30), default="INDIVIDUAL", server_default="INDIVIDUAL", nullable=False)
    order_index = Column(Integer, default=1, nullable=False)
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    deactivated_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    round = relationship("ReviewRound", back_populates="components")
    scores = relationship("ComponentScore", back_populates="component")

    __table_args__ = (
        UniqueConstraint("round_id", "id", name="uq_assessment_component_round_id"),
        CheckConstraint("max_score > 0", name="chk_component_max_score_positive"),
        CheckConstraint("order_index >= 1", name="chk_component_order_positive"),
        CheckConstraint(
            "assessment_type IN ('INDIVIDUAL', 'GROUP_SHARED')",
            name="chk_component_assessment_type_valid",
        ),
    )


class ComponentScore(Base):
    __tablename__ = "component_scores"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    result_entry_id = Column(Integer, ForeignKey("result_entries.id", ondelete="RESTRICT"), nullable=False, index=True)
    component_id = Column(Integer, ForeignKey("assessment_components.id", ondelete="RESTRICT"), nullable=False, index=True)
    score = Column(Numeric(8, 2), nullable=True)
    is_cleared = Column(Boolean, default=False, server_default="false", nullable=False)
    cleared_at = Column(DateTime(timezone=True), nullable=True)
    cleared_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    clear_reason = Column(Text, nullable=True)
    version = Column(Integer, default=1, server_default="1", nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    result_entry = relationship("ResultEntry", back_populates="component_scores")
    component = relationship("AssessmentComponent", back_populates="scores")
    cleared_by = relationship("User", foreign_keys=[cleared_by_id])

    __table_args__ = (
        UniqueConstraint("result_entry_id", "component_id", name="uq_result_entry_component"),
        CheckConstraint(
            "(is_cleared = TRUE AND score IS NULL AND cleared_at IS NOT NULL) OR "
            "(is_cleared = FALSE AND score IS NOT NULL AND score >= 0)",
            name="chk_component_score_state_and_non_negative",
        ),
        CheckConstraint("version >= 1", name="chk_component_score_version_positive"),
    )


class ResultPublicationSnapshot(Base):
    """Immutable snapshot created once per published round."""
    __tablename__ = "result_publication_snapshots"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False, index=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False, unique=True, index=True)
    published_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    published_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    idempotency_key = Column(String(128), nullable=True)
    entry_count = Column(Integer, nullable=False)
    snapshot_payload = Column(JSONType, nullable=False)
    content_hash = Column(String(64), nullable=False)

    round = relationship("ReviewRound", back_populates="publication_snapshot", foreign_keys=[round_id])
    published_by = relationship("User", foreign_keys=[published_by_id])

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "round_id"],
            ["review_rounds.workspace_id", "review_rounds.id"],
            ondelete="RESTRICT",
            name="fk_pub_snapshot_workspace_round",
        ),
        CheckConstraint("entry_count >= 0", name="chk_pub_snapshot_entry_count_non_negative"),
        Index(
            "uq_pub_snapshot_ws_idempotency_key",
            "workspace_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
    )


class MarkChangeHistory(Base):
    """Append-only history of every mark, absence, clear, flag, withhold, and correction change."""
    __tablename__ = "mark_change_history"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False, index=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False, index=True)
    result_entry_id = Column(Integer, ForeignKey("result_entries.id", ondelete="RESTRICT"), nullable=True, index=True)
    component_id = Column(Integer, ForeignKey("assessment_components.id", ondelete="RESTRICT"), nullable=True, index=True)
    student_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    source = Column(String(32), nullable=False)
    action = Column(String(32), nullable=False)
    old_value = Column(Numeric(8, 2), nullable=True)
    new_value = Column(Numeric(8, 2), nullable=True)
    old_row_status = Column(String(20), nullable=True)
    new_row_status = Column(String(20), nullable=True)
    reason = Column(Text, nullable=True)
    request_id = Column(String(100), nullable=True)
    metadata_json = Column(JSONType, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    actor = relationship("User", foreign_keys=[actor_id])
    student = relationship("User", foreign_keys=[student_id])

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "round_id"],
            ["review_rounds.workspace_id", "review_rounds.id"],
            ondelete="RESTRICT",
            name="fk_mark_history_workspace_round",
        ),
        CheckConstraint(
            "source IN ('manual', 'import', 'correction', 'review_eval', 'clear', 'flag', 'withhold', 'absence', 'migration')",
            name="chk_mark_history_source_valid",
        ),
        CheckConstraint(
            "action IN ('SET', 'UPDATE', 'CLEAR', 'CORRECT', 'MARK_ABSENT', 'FLAG', 'UNFLAG', 'WITHHOLD', 'UNWITHHOLD', 'BASELINE')",
            name="chk_mark_history_action_valid",
        ),
        Index("ix_mark_history_ws_round_created_id_desc", "workspace_id", "round_id", created_at.desc(), id.desc()),
    )


class RoundLifecycleEvent(Base):
    """Append-only ledger of round status transitions."""
    __tablename__ = "round_lifecycle_events"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False, index=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False, index=True)
    from_status = Column(String(30), nullable=False)
    to_status = Column(String(30), nullable=False)
    action = Column(String(40), nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    comment = Column(Text, nullable=True)
    request_id = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    round = relationship("ReviewRound", back_populates="lifecycle_events", foreign_keys=[round_id])
    actor = relationship("User", foreign_keys=[actor_id])

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "round_id"],
            ["review_rounds.workspace_id", "review_rounds.id"],
            ondelete="RESTRICT",
            name="fk_round_lifecycle_workspace_round",
        ),
        CheckConstraint(
            "from_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED')",
            name="chk_round_lifecycle_from_valid",
        ),
        CheckConstraint(
            "to_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED')",
            name="chk_round_lifecycle_to_valid",
        ),
        Index("ix_round_lifecycle_ws_round_id_desc", "workspace_id", "round_id", id.desc()),
    )


class IdempotencyKey(Base):
    """Persisted idempotency records for safe retries of publish and CSV import confirmation."""
    __tablename__ = "idempotency_keys"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    scope = Column(String(64), nullable=False)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    idempotency_key = Column(String(128), nullable=False)
    request_hash = Column(String(64), nullable=False)
    status_code = Column(Integer, nullable=False)
    response_payload = Column(JSONType, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        UniqueConstraint("scope", "workspace_id", "idempotency_key", name="uq_idempotency_scope_ws_key"),
    )


class MigrationStage4Quarantine(Base):
    """Non-destructive quarantine ledger for legacy Stage 4 pre-flight violations and ambiguities."""
    __tablename__ = "migration_stage4_quarantine"

    id = Column(Integer, primary_key=True, autoincrement=True)
    entity_type = Column(String(64), nullable=False)
    entity_id = Column(String(100), nullable=False)
    workspace_id = Column(String(100), nullable=True)
    round_id = Column(Integer, nullable=True)
    category = Column(String(80), nullable=False)
    details = Column(JSONType, nullable=False)
    quarantined_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "category", name="uq_stage4_quarantine_entry"),
    )


for _append_only_model in (
    ResultCorrection,
    ResultPublicationSnapshot,
    MarkChangeHistory,
    RoundLifecycleEvent,
):
    event.listen(_append_only_model, "before_update", _reject_append_only_mutation)
    event.listen(_append_only_model, "before_delete", _reject_append_only_mutation)

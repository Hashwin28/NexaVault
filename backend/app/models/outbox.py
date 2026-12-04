"""
Transactional Outbox and Event Infrastructure Persistence Models.

Provides SQLAlchemy models for the PostgreSQL-backed Transactional Outbox
and consumer idempotency tracking.
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, DateTime, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import JSON
from app.db.base import Base

# Dialect-agnostic JSON column (PostgreSQL JSONB with fallback to standard JSON)
JSONType = JSON().with_variant(JSONB, "postgresql")


class OutboxEvent(Base):
    """
    Append-only outbox table storing domain events produced during business mutations.
    Committed atomically in the same database transaction as aggregate state changes.
    """
    __tablename__ = "outbox_events"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    aggregate_type = Column(String(100), nullable=False, index=True)
    aggregate_id = Column(String(100), nullable=False, index=True)
    event_type = Column(String(100), nullable=False, index=True)
    event_version = Column(Integer, default=1, nullable=False)
    payload = Column(JSONType, nullable=False)
    status = Column(String(20), default="PENDING", nullable=False, index=True)  # PENDING, PROCESSING, PROCESSED, FAILED, DEAD_LETTER
    attempt_count = Column(Integer, default=0, nullable=False)
    next_retry_at = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)

    def __repr__(self):
        return f"<OutboxEvent id={self.id} type={self.event_type} agg={self.aggregate_type}:{self.aggregate_id} status={self.status}>"


class IdempotentConsumerLog(Base):
    """
    Tracks processed event IDs per consumer to ensure strict at-least-once idempotency.
    """
    __tablename__ = "idempotent_consumer_log"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    consumer_name = Column(String(100), nullable=False, index=True)
    event_id = Column(String(36), nullable=False, index=True)
    processed_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        UniqueConstraint("consumer_name", "event_id", name="uq_consumer_event"),
    )

    def __repr__(self):
        return f"<IdempotentConsumerLog consumer={self.consumer_name} event_id={self.event_id}>"

"""
SQLAlchemy Implementation of the Transactional Outbox Repository.
"""

from datetime import datetime, timezone, timedelta
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

from src.shared.application.ports.outbox import OutboxRepository
from src.shared.domain.events import DomainEvent
from app.models.outbox import OutboxEvent


class SQLAlchemyOutboxRepository(OutboxRepository):
    """
    Persists domain events to PostgreSQL outbox within the caller's active database session.
    """

    def __init__(self, session: Session):
        self._session = session

    def save(self, event: DomainEvent, aggregate_type: str, aggregate_id: str) -> None:
        """Appends a domain event to the outbox table."""
        outbox_row = OutboxEvent(
            id=event.event_id,
            aggregate_type=aggregate_type,
            aggregate_id=str(aggregate_id),
            event_type=event.event_type,
            event_version=event.event_version,
            payload=event.to_payload(),
            status="PENDING",
            attempt_count=0,
            created_at=event.occurred_at,
        )
        self._session.add(outbox_row)

    def fetch_pending_events(self, batch_size: int = 50) -> List[OutboxEvent]:
        """
        Fetches unprocessed events using pessimistic row locking to allow safe concurrent workers.
        Uses SKIP LOCKED on PostgreSQL to prevent worker thread blocking.
        """
        now_utc = datetime.now(timezone.utc)
        query = (
            self._session.query(OutboxEvent)
            .filter(
                OutboxEvent.status == "PENDING",
                (OutboxEvent.next_retry_at == None) | (OutboxEvent.next_retry_at <= now_utc)  # noqa: E711
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
        )
        try:
            # PostgreSQL FOR UPDATE SKIP LOCKED
            return query.with_for_update(skip_locked=True).all()
        except Exception:
            # Fallback for SQLite in local test suites
            return query.all()

    def mark_processed(self, event_id: str) -> None:
        """Updates event status to PROCESSED."""
        event = self._session.query(OutboxEvent).filter(OutboxEvent.id == event_id).first()
        if event:
            event.status = "PROCESSED"
            event.processed_at = datetime.now(timezone.utc)

    def mark_failed(self, event_id: str, error_message: str, next_retry_seconds: Optional[int] = None) -> None:
        """Updates event failure status and schedules next exponential backoff retry."""
        event = self._session.query(OutboxEvent).filter(OutboxEvent.id == event_id).first()
        if event:
            event.attempt_count += 1
            event.last_error = error_message
            if event.attempt_count >= 5:
                event.status = "DEAD_LETTER"
                event.next_retry_at = None
            else:
                event.status = "PENDING"
                delay = next_retry_seconds or (2 ** event.attempt_count * 10)
                event.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)

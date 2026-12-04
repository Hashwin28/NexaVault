"""
Outbox Repository Port (Interface).
"""

from abc import ABC, abstractmethod
from typing import List, Optional, Any
from src.shared.domain.events import DomainEvent


class OutboxRepository(ABC):
    """
    Outbound port for persisting and fetching transactional outbox events.
    """

    @abstractmethod
    def save(self, event: DomainEvent, aggregate_type: str, aggregate_id: str) -> None:
        """Appends a domain event to the outbox inside the active transaction."""
        raise NotImplementedError

    @abstractmethod
    def fetch_pending_events(self, batch_size: int = 50) -> List[Any]:
        """Fetches pending events for dispatch using row-level locking."""
        raise NotImplementedError

    @abstractmethod
    def mark_processed(self, event_id: str) -> None:
        """Marks an outbox event as successfully processed."""
        raise NotImplementedError

    @abstractmethod
    def mark_failed(self, event_id: str, error_message: str, next_retry_seconds: Optional[int] = None) -> None:
        """Records an attempt failure and updates retry backoff."""
        raise NotImplementedError

"""
AggregateRoot Base Primitive.
"""

from typing import List, Any
from src.shared.domain.entity import Entity
from src.shared.domain.events import DomainEvent


class AggregateRoot(Entity):
    """
    Base Aggregate Root managing a lifecycle boundary and collecting domain events.
    """

    def __init__(self, id: Any):
        super().__init__(id)
        self._domain_events: List[DomainEvent] = []

    def record_event(self, event: DomainEvent) -> None:
        """Records a domain event produced by an internal state transition."""
        self._domain_events.append(event)

    def collect_events(self) -> List[DomainEvent]:
        """
        Drains all recorded domain events, clearing the internal collection.
        Typically called by repository or unit of work during transaction commit.
        """
        events = list(self._domain_events)
        self._domain_events.clear()
        return events

    @property
    def domain_events(self) -> List[DomainEvent]:
        return list(self._domain_events)

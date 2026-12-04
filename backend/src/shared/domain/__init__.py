"""
Pure Domain Primitives (Entities, Aggregates, Value Objects, Domain Events, Exceptions).
Zero external framework dependencies.
"""

from src.shared.domain.entity import Entity
from src.shared.domain.aggregate import AggregateRoot
from src.shared.domain.events import DomainEvent
from src.shared.domain.value_object import ValueObject
from src.shared.domain.exceptions import DomainException, EntityNotFoundException, InvariantViolationException

__all__ = [
    "Entity",
    "AggregateRoot",
    "DomainEvent",
    "ValueObject",
    "DomainException",
    "EntityNotFoundException",
    "InvariantViolationException",
]

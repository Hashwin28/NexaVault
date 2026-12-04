"""
Unit of Work Port (Interface).
"""

from abc import ABC, abstractmethod
from typing import Any


class UnitOfWork(ABC):
    """
    Abstract Unit of Work ensuring atomic transactions across aggregates and outbox events.
    """

    @abstractmethod
    def __enter__(self) -> "UnitOfWork":
        raise NotImplementedError

    @abstractmethod
    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        raise NotImplementedError

    @abstractmethod
    def commit(self) -> None:
        """Commits the active database transaction."""
        raise NotImplementedError

    @abstractmethod
    def rollback(self) -> None:
        """Rolls back the active database transaction."""
        raise NotImplementedError

"""
Base Entity Primitive for Domain-Driven Design.
"""

from typing import Any


class Entity:
    """
    Base domain entity identified by an immutable identity.
    Equality is defined exclusively by ID and entity type, not attributes.
    """

    def __init__(self, id: Any):
        if id is None:
            raise ValueError("Entity ID cannot be None.")
        self._id = id

    @property
    def id(self) -> Any:
        return self._id

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, self.__class__):
            return False
        return self.id == other.id

    def __hash__(self) -> int:
        return hash((self.__class__, self.id))

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id}>"

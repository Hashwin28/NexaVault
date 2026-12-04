"""
Value Object Base Primitive.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ValueObject:
    """
    Immutable value object defined exclusively by its attributes, not identity.
    Two value objects with identical attributes are considered equal.
    """
    pass

"""
Domain Exceptions Hierarchy.
"""

class DomainException(Exception):
    """Base exception for all domain logic violations."""
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class EntityNotFoundException(DomainException):
    """Raised when an aggregate or entity cannot be found by identifier."""
    def __init__(self, entity_name: str, entity_id: str):
        super().__init__(f"{entity_name} with ID '{entity_id}' not found.")
        self.entity_name = entity_name
        self.entity_id = entity_id


class InvariantViolationException(DomainException):
    """Raised when a business rule or invariant is violated."""
    pass

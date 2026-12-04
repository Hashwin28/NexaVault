"""
Base Domain Event Primitive.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Any


@dataclass(frozen=True)
class DomainEvent:
    """
    Immutable representation of an event that has occurred in the domain.
    """
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    event_version: int = 1

    @property
    def event_type(self) -> str:
        return self.__class__.__name__

    def to_payload(self) -> Dict[str, Any]:
        """
        Converts event attributes into a serializable JSON dictionary.
        Subclasses can customize or rely on standard dict representation.
        """
        data = dict(self.__dict__)
        # Convert datetimes to ISO strings
        for k, v in data.items():
            if isinstance(v, datetime):
                data[k] = v.isoformat()
        return data

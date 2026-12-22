"""
Consistent Pagination & Keyset Cursor Utilities (Stage 4).

Single shared contract across NexaVault:
- Default limit: 25
- Maximum limit: 100
- Offset pagination envelope: { items, total, limit, offset, page, total_pages }
- Keyset (cursor) pagination envelope: { items, next_cursor, has_more, limit }
"""

from __future__ import annotations

import base64
import json
import math
from datetime import datetime, timezone
from typing import Any, Dict, Generic, List, Optional, Tuple, TypeVar

from pydantic import BaseModel

DEFAULT_PAGE_LIMIT = 25
MAX_PAGE_LIMIT = 100

T = TypeVar("T")


class OffsetPaginatedResponse(BaseModel, Generic[T]):
    items: List[T]
    total: int
    limit: int
    offset: int
    page: int
    total_pages: int


class CursorPaginatedResponse(BaseModel, Generic[T]):
    items: List[T]
    next_cursor: Optional[str] = None
    has_more: bool = False
    limit: int


def build_offset_meta(total: int, limit: int, offset: int) -> Dict[str, int]:
    safe_limit = max(1, min(int(limit), MAX_PAGE_LIMIT))
    safe_offset = max(0, int(offset))
    page = (safe_offset // safe_limit) + 1
    total_pages = max(1, math.ceil(total / safe_limit)) if total > 0 else 1
    return {
        "total": int(total),
        "limit": safe_limit,
        "offset": safe_offset,
        "page": page,
        "total_pages": total_pages,
    }


def encode_cursor(ts: Optional[datetime], row_id: int) -> str:
    """Encodes a deterministic (timestamp, unique_id) tiebreaker cursor as URL-safe base64 JSON."""
    if ts is not None:
        dt = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
        ts_str = dt.isoformat()
    else:
        ts_str = None
    raw = json.dumps({"ts": ts_str, "id": int(row_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> Tuple[Optional[datetime], int]:
    """Decodes and validates a keyset cursor. Raises ValueError on malformed cursors."""
    if not cursor or not isinstance(cursor, str):
        raise ValueError("Cursor must be a non-empty string.")
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(decoded.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid pagination cursor.") from exc
    if not isinstance(data, dict) or "id" not in data:
        raise ValueError("Invalid pagination cursor payload.")
    try:
        row_id = int(data["id"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid pagination cursor id.") from exc
    if row_id < 0:
        raise ValueError("Invalid pagination cursor id.")
    ts_val: Optional[datetime] = None
    if data.get("ts") is not None:
        try:
            parsed = datetime.fromisoformat(str(data["ts"]).replace("Z", "+00:00"))
            ts_val = parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
        except ValueError as exc:
            raise ValueError("Invalid pagination cursor timestamp.") from exc
    return ts_val, row_id

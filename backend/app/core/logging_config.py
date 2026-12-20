"""
Structured JSON Logging & Request Correlation ID Context Module.

Provides:
- Async-safe ContextVar for X-Request-ID propagation across request lifecycles.
- Input validation/sanitization for incoming X-Request-ID headers.
- JSON log formatter emitting UTC timestamps, levels, logger names, and HTTP metadata
  while redacting sensitive tokens and credentials.
"""

import json
import logging
import re
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Optional

from app.core.config import settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9\-_.]{8,64}$")
_SENSITIVE_PATTERN = re.compile(
    r"(?i)(authorization|password|refresh_token|access_token|jwt_secret)\s*[:=]\s*(?:bearer\s+)?\S+"
)
_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-_.=]+")


def validate_or_generate_request_id(incoming: Optional[str]) -> str:
    """Validates an incoming X-Request-ID or generates a new UUID4 hex string."""
    if incoming:
        cleaned = incoming.strip()
        if _VALID_REQUEST_ID_RE.match(cleaned):
            return cleaned
    return uuid.uuid4().hex


def _redact_sensitive(text: str) -> str:
    if not text:
        return text
    redacted = _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", text)
    return _BEARER_PATTERN.sub("Bearer [REDACTED]", redacted)


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON for log aggregation platforms."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact_sensitive(record.getMessage()),
            "request_id": getattr(record, "request_id", None) or request_id_ctx.get(),
            "environment": settings.ENVIRONMENT,
        }

        for field in ("method", "path", "status_code", "duration_ms"):
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val

        if record.exc_info:
            payload["exception"] = _redact_sensitive(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


def configure_logging() -> None:
    """Configures structured JSON logging for NexaVault application loggers."""
    level = getattr(logging, settings.LOG_LEVEL, logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    app_logger = logging.getLogger("nexavault")
    app_logger.setLevel(level)
    app_logger.handlers = [handler]
    app_logger.propagate = False

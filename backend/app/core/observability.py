"""
Sentry Error Tracking & Observability Integration Module.

Initializes Sentry only when SENTRY_DSN is configured, scrubs sensitive headers/fields,
and attaches request_id context without sending PII.
"""

import logging
from typing import Any, Dict, Optional

from app.core.config import settings
from app.core.logging_config import request_id_ctx

try:
    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
except ImportError:  # pragma: no cover - optional fallback if package not installed
    sentry_sdk = None
    FastApiIntegration = None

logger = logging.getLogger("nexavault.observability")

_SENSITIVE_KEYS = {"authorization", "cookie", "set-cookie", "x-api-key", "password", "token", "access_token", "refresh_token", "secret"}


def _scrub_dict(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    cleaned: Dict[str, Any] = {}
    for k, v in data.items():
        if str(k).lower() in _SENSITIVE_KEYS:
            cleaned[k] = "[Filtered]"
        elif isinstance(v, dict):
            cleaned[k] = _scrub_dict(v)
        else:
            cleaned[k] = v
    return cleaned


def _before_send(event: Dict[str, Any], hint: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req = event.get("request")
    if isinstance(req, dict):
        if "headers" in req:
            req["headers"] = _scrub_dict(req["headers"])
        if "data" in req and isinstance(req["data"], dict):
            req["data"] = _scrub_dict(req["data"])
        if "cookies" in req:
            req["cookies"] = "[Filtered]"

    event.setdefault("tags", {})
    event["tags"]["request_id"] = request_id_ctx.get()
    return event


def init_sentry() -> bool:
    """Initializes Sentry SDK when SENTRY_DSN is set. Returns True if enabled."""
    if not settings.SENTRY_DSN or sentry_sdk is None:
        return False

    integrations = [FastApiIntegration()] if FastApiIntegration is not None else []
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENVIRONMENT,
        release=settings.RELEASE_VERSION,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        send_default_pii=False,
        before_send=_before_send,
        integrations=integrations,
    )
    logger.info("Sentry error tracking initialized")
    return True


def capture_exception_with_context(exc: Exception) -> None:
    """Captures an exception to Sentry (if active) with current request_id tag."""
    if sentry_sdk is None or not settings.SENTRY_DSN:
        return
    with sentry_sdk.push_scope() as scope:
        scope.set_tag("request_id", request_id_ctx.get())
        sentry_sdk.capture_exception(exc)

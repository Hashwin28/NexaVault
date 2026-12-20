# NexaVault — Structured Logging & Observability

**Implementation Files:**
- `backend/app/core/logging_config.py`
- `backend/app/core/observability.py`
- `backend/app/main.py` (`RequestContextMiddleware`, exception handlers)

---

## 1. Structured JSON Logging

Every log emitted under the `nexavault` logger hierarchy (`nexavault.http`, `nexavault.error`, `nexavault.cache`, `nexavault.observability`) is formatted as single-line JSON by `JsonFormatter`:

```json
{
  "timestamp": "2026-12-20T14:21:00.123456+00:00",
  "level": "INFO",
  "logger": "nexavault.http",
  "message": "HTTP request completed",
  "request_id": "stage1-trace-0001",
  "environment": "staging",
  "method": "GET",
  "path": "/health/ready",
  "status_code": 200,
  "duration_ms": 2.41
}
```

### Sensitive Data Protection
- Request/response bodies and `Authorization` headers are **never** logged.
- `_redact_sensitive()` scrubs `authorization`, `password`, `refresh_token`, `access_token`, `jwt_secret`, and `Bearer <token>` patterns if encountered in log messages or exception strings.

---

## 2. Request Correlation IDs (`X-Request-ID`)

- Handled by `RequestContextMiddleware` (outermost middleware in `backend/app/main.py`).
- Incoming `X-Request-ID` headers are accepted **only** if matching `^[A-Za-z0-9\-_.]{8,64}$`; otherwise a fresh 32-character UUID4 hex string is generated.
- Stored in `contextvars.ContextVar("request_id")` and reset in `finally` to prevent async context leakage.
- Returned in every `X-Request-ID` HTTP response header and in `HTTPException` / `500` JSON error payloads (`{"detail": "...", "request_id": "..."}`).

---

## 3. Sentry Error Tracking

- Configured via `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE` (default `0.1`), `ENVIRONMENT`, and `RELEASE_VERSION` in `backend/app/core/config.py`.
- `init_sentry()` is a no-op when `SENTRY_DSN` is unset (safe for local dev and CI).
- `send_default_pii=False` and `_before_send` scrubs `authorization`, `cookie`, `x-api-key`, `password`, `token`, `secret` keys and tags events with `request_id`.

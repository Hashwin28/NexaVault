import time
import os
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy import text
from slowapi.errors import RateLimitExceeded

from app.core.config import settings
from app.core.logging_config import (
    configure_logging,
    request_id_ctx,
    validate_or_generate_request_id,
)
from app.core.observability import init_sentry, capture_exception_with_context
from app.core.rate_limit import limiter, rate_limit_exceeded_handler
from app.domain.results_state_machine import ResultsDomainError
from app.api.v1.router import api_router
from app.db.session import engine

configure_logging()
init_sentry()
http_logger = logging.getLogger("nexavault.http")
error_logger = logging.getLogger("nexavault.error")

# ---------------------------------------------------------------------------
# Application Initialization & Lifespan Management
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    yield

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    docs_url=f"{settings.API_V1_STR}/docs",
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)

# Custom Middleware to enforce no-store on all authenticated and private API responses
# preventing CDN / Vercel Edge proxies from caching private user data, while allowing image caching
class NoCacheMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        if request.url.path.startswith(settings.API_V1_STR) or request.url.path.startswith("/api/"):
            if "/notices/images/" in request.url.path:
                response.headers["Cache-Control"] = "private, max-age=3600"
            else:
                response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0, private"
                response.headers["Pragma"] = "no-cache"
                response.headers["Expires"] = "0"
        return response

class BuildingModeMiddleware(BaseHTTPMiddleware):
    """
    Centralized Building / Maintenance Mode gate.
    When settings.BUILDING_MODE is enabled, blocks authentication and all
    application/protected endpoints with 503 Service Unavailable while keeping
    health probes and CORS preflight operational.
    """

    ALLOWED_PATHS = {
        "/",
        "/health",
        "/health/live",
        "/health/ready",
        f"{settings.API_V1_STR}/health",
        f"{settings.API_V1_STR}/health/live",
        f"{settings.API_V1_STR}/health/ready",
    }

    async def dispatch(self, request: Request, call_next):
        if (
            settings.BUILDING_MODE
            and request.method.upper() != "OPTIONS"
            and request.url.path not in self.ALLOWED_PATHS
        ):
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "NexaVault is currently in Building Mode and undergoing scheduled development. Access is temporarily unavailable.",
                    "building_mode": True,
                },
            )
        return await call_next(request)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns/validates X-Request-ID, logs structured JSON access logs, and guarantees context cleanup."""

    async def dispatch(self, request: Request, call_next):
        req_id = validate_or_generate_request_id(request.headers.get("X-Request-ID"))
        token = request_id_ctx.set(req_id)
        start = time.perf_counter()
        status_code = 500
        try:
            response: Response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            http_logger.info(
                "HTTP request completed",
                extra={
                    "request_id": req_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_ctx.reset(token)


@app.exception_handler(ResultsDomainError)
async def results_domain_error_handler(request: Request, exc: ResultsDomainError):
    req_id = request_id_ctx.get()
    payload = {
        "detail": exc.message,
        "error_code": exc.error_code,
        **exc.extra,
        "request_id": req_id,
    }
    return JSONResponse(
        status_code=exc.http_status,
        content=payload,
        headers={"X-Request-ID": req_id},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    req_id = request_id_ctx.get()
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "request_id": req_id},
        headers={"X-Request-ID": req_id},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    req_id = request_id_ctx.get()
    error_logger.exception(
        "Unhandled server exception",
        extra={"request_id": req_id, "method": request.method, "path": request.url.path, "status_code": 500},
    )
    capture_exception_with_context(exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": req_id},
        headers={"X-Request-ID": req_id},
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Applies baseline HTTP security headers across API responses."""

    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if not request.url.path.startswith(f"{settings.API_V1_STR}/docs"):
            response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if settings.ENVIRONMENT.lower() in ("production", "staging") or request.url.scheme == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(NoCacheMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(BuildingModeMiddleware)

# CORS middleware for Vite frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Accept", "Origin"],
    expose_headers=["X-Request-ID", "Content-Disposition"],
)
# Outermost middleware: wraps CORS, BuildingMode, and route handlers
app.add_middleware(RequestContextMiddleware)

# Include API v1 routes
app.include_router(api_router, prefix=settings.API_V1_STR)

# Uploaded file storage is managed with authenticated authorization; unauthenticated public static mount removed (ADR-002, Phase 1)

# Throttle timestamp to ensure Neon database is pinged at most once per 60 seconds
_last_wake_timestamp = 0.0

@app.get(f"{settings.API_V1_STR}/health/live")
@app.get("/health/live")
def health_live():
    """Liveness probe: verifies FastAPI process responsiveness without external DB dependency."""
    return {"status": "alive", "environment": settings.ENVIRONMENT}


@app.get(f"{settings.API_V1_STR}/health/ready")
@app.get("/health/ready")
def health_ready():
    """Readiness probe: verifies PostgreSQL connectivity and required local storage initialization."""
    upload_ready = os.path.isdir(settings.UPLOAD_DIR)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        error_logger.warning("Readiness check failed: database unavailable")
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable", "storage": "ok" if upload_ready else "unavailable"},
        )

    if not upload_ready:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "ok", "storage": "unavailable"},
        )

    return {"status": "ready", "database": "ok", "storage": "ok"}


@app.get(f"{settings.API_V1_STR}/health")
@app.get("/health")
def health(wake_db: bool = False):
    """
    Intelligent health check endpoint.
    - Default (wake_db=False): Instantly returns 200 OK without touching DB (for Render platform health pings).
    - wake_db=True (from frontend Login mount): Throttled to ping Neon once/min and returns 'waking' rather than 500 if DB is resuming.
    """
    global _last_wake_timestamp
    if not wake_db:
        return {"server": "online", "database": "skipped", "building_mode": settings.BUILDING_MODE}

    now = time.monotonic()
    if now - _last_wake_timestamp < 60:
        return {"server": "online", "database": "recently_checked", "building_mode": settings.BUILDING_MODE}

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        _last_wake_timestamp = time.monotonic()
        return {"server": "online", "database": "active", "building_mode": settings.BUILDING_MODE}
    except Exception as exc:
        return {"server": "online", "database": "waking", "message": "Database compute is resuming", "building_mode": settings.BUILDING_MODE}

from app.core.cache import cache

@app.get(f"{settings.API_V1_STR}/cache/stats")
def get_cache_stats():
    """
    Returns real-time in-memory cache telemetry: hits, misses, hit rate, entry count, etc.
    """
    return cache.stats()

@app.get("/")
def root():
    return {
        "name": settings.PROJECT_NAME,
        "status": "building" if settings.BUILDING_MODE else "online",
        "building_mode": settings.BUILDING_MODE,
        "docs": f"{settings.API_V1_STR}/docs"
    }

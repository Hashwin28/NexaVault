import time
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy import text

from app.core.config import settings
from app.api.v1.router import api_router
from app.db.session import engine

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

    ALLOWED_PATHS = {"/", "/health", f"{settings.API_V1_STR}/health"}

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


app.add_middleware(NoCacheMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(BuildingModeMiddleware)

# CORS middleware for Vite frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API v1 routes
app.include_router(api_router, prefix=settings.API_V1_STR)

# Uploaded file storage is managed with authenticated authorization; unauthenticated public static mount removed (ADR-002, Phase 1)

# Throttle timestamp to ensure Neon database is pinged at most once per 60 seconds
_last_wake_timestamp = 0.0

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

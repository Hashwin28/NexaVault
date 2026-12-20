import ipaddress
from typing import Optional

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core.config import settings
from app.core.logging_config import request_id_ctx


def _normalize_ip(candidate: str) -> Optional[str]:
    """Validate and normalize an IPv4/IPv6 literal, returning None for invalid/spoofed strings."""
    cleaned = candidate.strip()
    if not cleaned:
        return None
    # Strip optional bracketed IPv6 or :port suffix only for IPv4:port
    if cleaned.startswith("[") and "]" in cleaned:
        cleaned = cleaned[1 : cleaned.index("]")]
    elif cleaned.count(":") == 1 and "." in cleaned:
        cleaned = cleaned.split(":", 1)[0]
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def get_real_client_ip(request: Request) -> str:
    """
    Extract client IP safely.
    - When TRUST_PROXY_HEADERS is False: ignores forwarded headers and uses socket remote address.
    - When TRUST_PROXY_HEADERS is True: selects the rightmost non-proxy client IP from
      X-Forwarded-For using TRUSTED_PROXY_HOPS so client-injected leftmost IPs cannot bypass
      rate limits, falling back to a validated X-Real-IP or socket remote address.
    """
    if settings.TRUST_PROXY_HEADERS:
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            valid_ips = []
            for part in forwarded_for.split(","):
                ip = _normalize_ip(part)
                if ip:
                    valid_ips.append(ip)
            if valid_ips:
                hops = max(1, int(getattr(settings, "TRUSTED_PROXY_HOPS", 1)))
                idx = max(0, len(valid_ips) - hops)
                return valid_ips[idx]
        real_ip = request.headers.get("X-Real-IP")
        if real_ip:
            normalized = _normalize_ip(real_ip)
            if normalized:
                return normalized
    return get_remote_address(request) or "127.0.0.1"


limiter = Limiter(
    key_func=get_real_client_ip,
    enabled=settings.RATE_LIMIT_ENABLED,
)


async def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    request_id = request_id_ctx.get()
    headers = {}
    if request_id:
        headers["X-Request-ID"] = request_id
    retry_after = getattr(exc, "retry_after", None)
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Rate limit exceeded. Please try again later.",
            "request_id": request_id,
        },
        headers=headers,
    )

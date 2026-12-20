"""API security: authentication, RBAC, rate limiting, security headers, and body size limits."""

from __future__ import annotations

import hmac
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock

from fastapi import Depends, Header, HTTPException, Request, status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from app.config import settings

ROLE_ORDER = {"viewer": 1, "operator": 2, "admin": 3}


@dataclass(frozen=True)
class AuthPrincipal:
    actor_id: str
    role: str


def _parse_api_keys() -> dict[str, AuthPrincipal]:
    """Build token -> AuthPrincipal map from settings.

    Format in settings.api_keys_raw: comma-separated `token:role:actor_id`
    or `token:role`.
    """
    mapping: dict[str, AuthPrincipal] = {}
    raw = (settings.api_keys or "").strip()
    if not raw:
        return mapping
    for entry in raw.split(","):
        parts = [p.strip() for p in entry.split(":") if p.strip()]
        if len(parts) >= 2 and parts[1] in ROLE_ORDER:
            token = parts[0]
            role = parts[1]
            actor = parts[2] if len(parts) >= 3 else f"{role}_user"
            mapping[token] = AuthPrincipal(actor_id=actor, role=role)
    return mapping


def resolve_principal(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> AuthPrincipal:
    """Authenticate caller via Bearer token or X-API-Key when auth is enabled."""
    if not settings.auth_enabled:
        return AuthPrincipal(actor_id="local_operator", role="admin")

    token = None
    if x_api_key:
        token = x_api_key.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    keys = _parse_api_keys()
    for known_token, principal in keys.items():
        if hmac.compare_digest(token.encode("utf-8"), known_token.encode("utf-8")):
            return principal

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_role(min_role: str):
    """FastAPI dependency enforcing minimum RBAC role (viewer < operator < admin)."""
    required_level = ROLE_ORDER[min_role]

    def _dependency(principal: AuthPrincipal = Depends(resolve_principal)) -> AuthPrincipal:
        if ROLE_ORDER.get(principal.role, 0) < required_level:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions: '{min_role}' role required.",
            )
        return principal

    return _dependency


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach strict HTTP security headers on every response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
        )
        if settings.environment == "production":
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized request bodies before parsing."""

    def __init__(self, app, max_bytes: int | None = None) -> None:
        super().__init__(app)
        self.max_bytes = max_bytes or settings.max_request_bytes

    async def dispatch(self, request: Request, call_next) -> Response:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": "Request payload exceeds maximum allowed size."},
                    )
            except ValueError:
                return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header."})
        body = await request.body()
        if len(body) > self.max_bytes:
            return JSONResponse(
                status_code=413,
                content={"detail": "Request payload exceeds maximum allowed size."},
            )
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """In-memory sliding-window per-IP rate limiter."""

    def __init__(self, app, max_requests: int | None = None, window_seconds: int = 60) -> None:
        super().__init__(app)
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    async def dispatch(self, request: Request, call_next) -> Response:
        limit = self.max_requests if self.max_requests is not None else settings.rate_limit_per_minute
        if limit <= 0 or request.url.path in ("/api/health", "/"):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        # Do not rate-limit Starlette TestClient unless explicitly requested by a test
        if client_ip == "testclient" and request.headers.get("x-enforce-rate-limit") != "1":
            return await call_next(request)
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            q = self._hits[client_ip]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please retry shortly."},
                    headers={"Retry-After": str(self.window_seconds)},
                )
            q.append(now)

        return await call_next(request)


__all__ = [
    "AuthPrincipal",
    "RateLimitMiddleware",
    "RequestSizeLimitMiddleware",
    "SecurityHeadersMiddleware",
    "require_role",
    "resolve_principal",
]

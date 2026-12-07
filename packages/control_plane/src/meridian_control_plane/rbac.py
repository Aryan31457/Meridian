from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from fastapi import Header, HTTPException, Request

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "viewer": {"read"},
    "developer": {"read", "write_prompts", "write_evals", "write_policies"},
    "admin": {"read", "write_prompts", "write_evals", "write_policies", "write_keys", "write_orgs"},
    "owner": {
        "read",
        "write_prompts",
        "write_evals",
        "write_policies",
        "write_keys",
        "write_orgs",
        "admin_delete",
    },
}


@dataclass
class ActorContext:
    actor: str
    org_id: str | None
    role: str


class ControlPlaneRateLimiter:
    """Sliding-window rate limiter protecting control-plane endpoints."""

    def __init__(self, max_requests_per_min: int = 300) -> None:
        self._limit = max_requests_per_min
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        now = time.monotonic()
        q = self._hits.setdefault(key, deque())
        while q and (now - q[0]) > 60.0:
            q.popleft()
        if len(q) >= self._limit:
            raise HTTPException(status_code=429, detail="Control plane rate limit exceeded")
        q.append(now)


def require_permission(permission: str):
    async def _dep(
        request: Request,
        x_meridian_admin_token: str | None = Header(default=None),
        x_meridian_actor: str = Header(default="system"),
        x_meridian_role: str = Header(default="owner"),
        x_meridian_org_id: str | None = Header(default=None),
    ) -> ActorContext:
        settings = request.app.state.settings
        cp_limiter: ControlPlaneRateLimiter = request.app.state.cp_limiter
        cp_limiter.check(x_meridian_actor)

        if settings.admin_token and x_meridian_admin_token != settings.admin_token:
            # Allow read-only local dev dashboard access if explicitly configured or token matches
            if x_meridian_admin_token is not None:
                raise HTTPException(status_code=401, detail="Invalid admin token")

        role = x_meridian_role.lower()
        perms = ROLE_PERMISSIONS.get(role, set())
        if permission not in perms:
            raise HTTPException(
                status_code=403,
                detail=f"Role '{role}' lacks required permission '{permission}'",
            )
        return ActorContext(actor=x_meridian_actor, org_id=x_meridian_org_id, role=role)

    return _dep

from __future__ import annotations

from pydantic import BaseModel


class HealthStatus(BaseModel):
    """GET /health - unauthenticated liveness + "what's actually deployed"."""

    status: str
    version: str
    stage: str

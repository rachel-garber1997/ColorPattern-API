from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PatternBase(BaseModel):
    """Placeholder shape - the real color-pattern data model hasn't been decided yet.

    This exists only to prove the DynamoDB connection end-to-end; expect it to
    be replaced once the actual fields/endpoints are designed.
    """

    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)


class PatternCreate(PatternBase):
    """Payload accepted on POST /patterns."""


class PatternUpdate(BaseModel):
    """Payload accepted on PUT /patterns/{pattern_id}. All fields optional (partial update)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)


class Pattern(PatternBase):
    """Full pattern as stored in DynamoDB / returned to clients."""

    id: str
    created_at: str
    updated_at: str

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class FeedbackCategory(StrEnum):
    bug = "bug"
    feature_request = "feature_request"


class SubmitFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: FeedbackCategory
    message: str = Field(..., min_length=1, max_length=2000)

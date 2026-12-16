import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

TrendDirection = Literal["insufficient_data", "improving", "stable", "declining"]


class TrendPoint(BaseModel):
    date: datetime
    session_id: uuid.UUID
    round_type: str
    overall_score: int
    pillar_scores: dict[str, float] | None = None
    wpm: int | None = None
    fillers_per_min: float | None = None


class TrendsResponse(BaseModel):
    points: list[TrendPoint]


class ReadinessResponse(BaseModel):
    readiness_score: int | None = None
    exam_session_count: int
    trend_direction: TrendDirection


class ChecklistItemResponse(BaseModel):
    id: uuid.UUID
    source_session_id: uuid.UUID | None = None
    target_role: str
    topic: str
    action_item: str
    is_completed: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class ChecklistUpdateRequest(BaseModel):
    is_completed: bool

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import get_current_user
from app.db.models import InterviewSession, User
from app.db.session import get_db
from app.schemas.analytics import (
    ReadinessResponse,
    TrendDirection,
    TrendPoint,
    TrendsResponse,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


def compute_readiness_metrics(
    scores: list[int],
) -> tuple[int | None, int, TrendDirection]:
    """Compute Exam-only Role Readiness Score and trend_direction from chronological scores."""
    n = len(scores)
    if n == 0:
        return None, 0, "insufficient_data"

    last_3 = scores[-3:]
    last_3_mean = sum(last_3) / len(last_3)
    all_mean = sum(scores) / n
    readiness_score = round(0.60 * last_3_mean + 0.40 * all_mean)

    if n < 2:
        direction: TrendDirection = "insufficient_data"
    else:
        if n <= 3:
            prior = scores[:-1]
            delta = scores[-1] - (sum(prior) / len(prior))
        else:
            recent_3 = scores[-3:]
            earlier = scores[:-3]
            delta = (sum(recent_3) / len(recent_3)) - (sum(earlier) / len(earlier))

        if delta >= 3.0:
            direction = "improving"
        elif delta <= -3.0:
            direction = "declining"
        else:
            direction = "stable"

    return readiness_score, n, direction


def _base_analytics_filters(
    user_id: Any,
    eval_mode: str,
    role: str | None = None,
) -> list[Any]:
    filters: list[Any] = [
        InterviewSession.user_id == user_id,
        InterviewSession.eval_mode == eval_mode,
        InterviewSession.status.in_(("completed", "partial")),
        InterviewSession.overall_score.is_not(None),
        InterviewSession.retake_type.is_distinct_from("micro_drill"),
    ]
    if role and role.strip():
        filters.append(func.lower(InterviewSession.target_role) == role.strip().lower())
    return filters


@router.get("/trends", response_model=TrendsResponse)
async def get_analytics_trends(
    eval_mode: Annotated[Literal["exam", "coach"], Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    role: str | None = None,
    round_type: Annotated[
        Literal["behavioral", "technical", "case_study", "hr_culture"] | None,
        Query(),
    ] = None,
) -> TrendsResponse:
    filters = _base_analytics_filters(current_user.id, eval_mode, role=role)
    if round_type is not None:
        filters.append(InterviewSession.round_type == round_type)

    stmt = (
        select(InterviewSession)
        .where(*filters)
        .options(selectinload(InterviewSession.report))
        .order_by(InterviewSession.created_at.asc())
    )
    sessions = list((await db.execute(stmt)).scalars().all())

    points: list[TrendPoint] = []
    for sess in sessions:
        pillar_scores: dict[str, float] | None = None
        if round_type is not None and sess.report is not None:
            pillar_scores = {
                str(p["pillar"]): float(p["score"])
                for p in (sess.report.rubric_scores or [])
                if isinstance(p, dict) and "pillar" in p and "score" in p
            }

        wpm: int | None = None
        fillers_per_min: float | None = None
        if (
            sess.modality == "voice"
            and sess.report is not None
            and isinstance(sess.report.voice_delivery_metrics, dict)
        ):
            vdm = sess.report.voice_delivery_metrics
            if vdm.get("average_wpm") is not None:
                wpm = int(vdm["average_wpm"])
            if vdm.get("fillers_per_minute") is not None:
                fillers_per_min = float(vdm["fillers_per_minute"])

        points.append(
            TrendPoint(
                date=sess.created_at,
                session_id=sess.id,
                round_type=sess.round_type,
                overall_score=int(sess.overall_score or 0),
                pillar_scores=pillar_scores,
                wpm=wpm,
                fillers_per_min=fillers_per_min,
            )
        )

    return TrendsResponse(points=points)


@router.get("/readiness", response_model=ReadinessResponse)
async def get_analytics_readiness(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    role: str | None = None,
) -> ReadinessResponse:
    filters = _base_analytics_filters(current_user.id, "exam", role=role)
    stmt = (
        select(InterviewSession.overall_score)
        .where(*filters)
        .order_by(InterviewSession.created_at.asc())
    )
    scores = [int(score) for score in (await db.execute(stmt)).scalars().all() if score is not None]
    readiness_score, count, direction = compute_readiness_metrics(scores)
    return ReadinessResponse(
        readiness_score=readiness_score,
        exam_session_count=count,
        trend_direction=direction,
    )

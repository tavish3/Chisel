import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.api.analytics import compute_readiness_metrics
from app.core.security import create_access_token, hash_password
from app.db.models import InterviewSession, SessionReport, User
from app.db.session import async_session_maker, engine
from app.main import app


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


@asynccontextmanager
async def _authed_clients():
    email_a = f"phase5-analytics-a-{uuid.uuid4().hex[:10]}@example.com"
    email_b = f"phase5-analytics-b-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user_a = User(
            email=email_a,
            password_hash=hash_password("testpassword123"),
            display_name="Analytics A",
            is_demo=False,
        )
        user_b = User(
            email=email_b,
            password_hash=hash_password("testpassword123"),
            display_name="Analytics B",
            is_demo=False,
        )
        db.add_all([user_a, user_b])
        await db.commit()
        await db.refresh(user_a)
        await db.refresh(user_b)
        uid_a, uid_b = user_a.id, user_b.id

    tok_a = create_access_token(uid_a)
    tok_b = create_access_token(uid_b)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tok_a}"},
        ) as client_a:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {tok_b}"},
            ) as client_b:
                yield client_a, client_b, uid_a, uid_b
    finally:
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id.in_([uid_a, uid_b])))
            await db.commit()


def test_readiness_and_trend_direction_math_for_all_n_cases() -> None:
    # n = 0
    assert compute_readiness_metrics([]) == (None, 0, "insufficient_data")

    # n = 1
    assert compute_readiness_metrics([78]) == (78, 1, "insufficient_data")

    # n = 2: delta = scores[-1] - scores[0]
    assert compute_readiness_metrics([70, 73]) == (round(0.6 * 71.5 + 0.4 * 71.5), 2, "improving")
    assert compute_readiness_metrics([70, 72]) == (71, 2, "stable")
    assert compute_readiness_metrics([75, 72]) == (74, 2, "declining")

    # n = 3: delta = scores[-1] - mean(scores[:2])
    # mean([70, 72]) = 71 -> 74 - 71 = +3 -> improving
    assert compute_readiness_metrics([70, 72, 74]) == (72, 3, "improving")
    # mean([70, 72]) = 71 -> 68 - 71 = -3 -> declining
    assert compute_readiness_metrics([70, 72, 68]) == (70, 3, "declining")
    # mean([70, 74]) = 72 -> 73 - 72 = +1 -> stable
    assert compute_readiness_metrics([70, 74, 73]) == (72, 3, "stable")

    # n = 4+: delta = mean(last 3) - mean(earlier)
    # earlier=[60], last_3=[70, 75, 80] (mean=75) -> delta=+15 -> improving
    score_4, count_4, dir_4 = compute_readiness_metrics([60, 70, 75, 80])
    # readiness = round(0.60 * 75 + 0.40 * 71.25) = round(45 + 28.5) = 74
    assert (score_4, count_4, dir_4) == (74, 4, "improving")

    # n = 5: earlier=[82, 84] (mean=83), last_3=[78, 79, 80] (mean=79) -> delta=-4 -> declining
    score_5, count_5, dir_5 = compute_readiness_metrics([82, 84, 78, 79, 80])
    assert (count_5, dir_5) == (5, "declining")
    assert score_5 == round(0.60 * 79.0 + 0.40 * ((82 + 84 + 78 + 79 + 80) / 5.0))

    # n = 6 stable: earlier=[75, 76, 77] (76), last_3=[77, 78, 76] (77) -> delta=+1 -> stable
    assert compute_readiness_metrics([75, 76, 77, 77, 78, 76])[2] == "stable"


async def _insert_analytics_session(
    user_id: uuid.UUID,
    *,
    eval_mode: str,
    round_type: str,
    target_role: str = "Backend Engineer",
    status: str = "completed",
    retake_type: str | None = None,
    modality: str = "text",
    overall_score: int | None = 80,
    created_at: datetime,
    pillar_score: float = 8.0,
    wpm: int | None = None,
    fillers_per_min: float | None = None,
) -> uuid.UUID:
    async with async_session_maker() as db:
        sess = InterviewSession(
            user_id=user_id,
            target_role=target_role,
            title=f"{target_role} — {round_type}",
            status=status,
            retake_type=retake_type,
            modality=modality,
            eval_mode=eval_mode,
            round_type=round_type,
            persona="friendly_peer",
            company_style="none",
            candidate_level="mid",
            target_level="senior",
            overall_score=overall_score,
            letter_grade="A-" if overall_score and overall_score >= 83 else "B",
            created_at=created_at,
        )
        db.add(sess)
        await db.flush()

        if overall_score is not None:
            pillars = (
                [
                    "Technical Accuracy",
                    "Architectural Depth",
                    "Trade-off Analysis",
                    "Edge Cases",
                    "Clarity",
                ]
                if round_type == "technical"
                else ["Situation Clarity", "Ownership", "Impact", "STAR", "Self-Awareness"]
            )
            vdm = (
                {
                    "average_wpm": wpm,
                    "pace_assessment": "optimal",
                    "total_filler_count": 3,
                    "fillers_per_minute": fillers_per_min,
                    "filler_breakdown": {"um": 3},
                    "long_silences": [],
                    "rambling_turn_indices": [],
                    "summary": "Optimal pace.",
                }
                if modality == "voice" and wpm is not None
                else None
            )
            db.add(
                SessionReport(
                    session_id=sess.id,
                    rubric_scores=[
                        {"pillar": name, "score": pillar_score, "rationale": "Ok."}
                        for name in pillars
                    ],
                    question_evaluations=[],
                    annotated_transcript=[],
                    red_flags=[],
                    areas_of_improvement=[],
                    voice_delivery_metrics=vdm,
                )
            )
        await db.commit()
        return sess.id


@pytest.mark.asyncio
async def test_trends_and_readiness_segregation_and_filtering() -> None:
    async with _authed_clients() as (client_a, client_b, uid_a, uid_b):
        base = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

        # User A Exam sessions: completed (NULL retake_type), partial, polish (included)
        s1 = await _insert_analytics_session(
            uid_a,
            eval_mode="exam",
            round_type="technical",
            status="completed",
            retake_type=None,
            modality="voice",
            overall_score=70,
            pillar_score=7.0,
            wpm=140,
            fillers_per_min=2.5,
            created_at=base,
        )
        s2 = await _insert_analytics_session(
            uid_a,
            eval_mode="exam",
            round_type="behavioral",
            status="partial",
            retake_type="polish",
            modality="text",
            overall_score=84,
            pillar_score=8.4,
            created_at=base + timedelta(days=1),
        )
        # Excluded: micro_drill, 0-attempted partial (overall_score=None), failed, coach mode
        await _insert_analytics_session(
            uid_a,
            eval_mode="exam",
            round_type="technical",
            status="completed",
            retake_type="micro_drill",
            overall_score=99,
            created_at=base + timedelta(days=2),
        )
        await _insert_analytics_session(
            uid_a,
            eval_mode="exam",
            round_type="technical",
            status="partial",
            retake_type=None,
            overall_score=None,
            created_at=base + timedelta(days=3),
        )
        await _insert_analytics_session(
            uid_a,
            eval_mode="exam",
            round_type="technical",
            status="failed",
            retake_type=None,
            overall_score=10,
            created_at=base + timedelta(days=4),
        )
        s_coach = await _insert_analytics_session(
            uid_a,
            eval_mode="coach",
            round_type="technical",
            status="completed",
            retake_type=None,
            overall_score=96,
            pillar_score=9.6,
            created_at=base + timedelta(days=5),
        )
        # User B Exam session (must never leak into User A)
        await _insert_analytics_session(
            uid_b,
            eval_mode="exam",
            round_type="technical",
            status="completed",
            overall_score=50,
            created_at=base + timedelta(days=6),
        )

        # Missing eval_mode rejected with 422
        assert (await client_a.get("/api/analytics/trends")).status_code == 422

        # Exam trends without round_type -> pillar_scores MUST be None
        exam_all = await client_a.get("/api/analytics/trends", params={"eval_mode": "exam"})
        assert exam_all.status_code == 200
        pts = exam_all.json()["points"]
        assert [p["session_id"] for p in pts] == [str(s1), str(s2)]
        assert pts[0]["pillar_scores"] is None
        assert pts[1]["pillar_scores"] is None
        assert pts[0]["wpm"] == 140
        assert pts[0]["fillers_per_min"] == 2.5
        assert pts[1]["wpm"] is None

        # Exam trends WITH round_type=technical -> pillar_scores populated
        exam_tech = await client_a.get(
            "/api/analytics/trends",
            params={"eval_mode": "exam", "round_type": "technical"},
        )
        assert exam_tech.status_code == 200
        tech_pts = exam_tech.json()["points"]
        assert len(tech_pts) == 1
        assert tech_pts[0]["session_id"] == str(s1)
        assert tech_pts[0]["pillar_scores"]["Technical Accuracy"] == 7.0

        # Coach trends strictly segregated from Exam
        coach_res = await client_a.get("/api/analytics/trends", params={"eval_mode": "coach"})
        assert coach_res.status_code == 200
        coach_pts = coach_res.json()["points"]
        assert [p["session_id"] for p in coach_pts] == [str(s_coach)]

        # Readiness uses Exam sessions [70, 84] (ignores coach, micro_drill, failed, null)
        readiness_a = await client_a.get(
            "/api/analytics/readiness", params={"role": "backend engineer"}
        )
        assert readiness_a.status_code == 200
        assert readiness_a.json() == {
            "readiness_score": 77,
            "exam_session_count": 2,
            "trend_direction": "improving",
        }

        # Role mismatch returns 0 count / None
        empty_role = await client_a.get(
            "/api/analytics/readiness", params={"role": "Product Manager"}
        )
        assert empty_role.status_code == 200
        assert empty_role.json() == {
            "readiness_score": None,
            "exam_session_count": 0,
            "trend_direction": "insufficient_data",
        }

        # User B readiness isolated
        readiness_b = await client_b.get("/api/analytics/readiness")
        assert readiness_b.json() == {
            "readiness_score": 50,
            "exam_session_count": 1,
            "trend_direction": "insufficient_data",
        }

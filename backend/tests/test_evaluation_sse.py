import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete, select

from app.core import sse as sse_module
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.sse import evaluation_bus
from app.db.models import InterviewSession, SessionReport, SessionTurn, User
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.graphs.live_interview.state import PlannedQuestion, SessionPlanOutput, TurnDecision
from app.graphs.post_interview.graph import run_post_interview_evaluation
from app.main import app, recover_orphaned_evaluations
from app.schemas.report import (
    AreaOfImprovement,
    OwnVoiceRewriteItem,
    OwnVoiceRewritesResult,
    PillarScore,
    QuestionGradeOutput,
    RedFlagsResult,
    RubricGradingResult,
    SynthesisResult,
    TranscriptAnnotationsResult,
)


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


@asynccontextmanager
async def _app_with_checkpointer():
    email = f"phase3-sse-{uuid.uuid4().hex[:10]}@example.com"
    email_other = f"phase3-other-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user = User(
            email=email,
            password_hash=hash_password("testpassword123"),
            display_name="SSE Tester",
            is_demo=False,
        )
        other = User(
            email=email_other,
            password_hash=hash_password("testpassword123"),
            display_name="Other User",
            is_demo=False,
        )
        db.add_all([user, other])
        await db.commit()
        await db.refresh(user)
        await db.refresh(other)
        user_id, other_id = user.id, other.id

    token = create_access_token(user_id)
    other_token = create_access_token(other_id)
    pool = AsyncConnectionPool(
        conninfo=settings.checkpointer_db_url,
        kwargs={"autocommit": True, "row_factory": dict_row},
        open=False,
    )
    await pool.open()
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    app.state.checkpointer_pool = pool
    app.state.checkpointer = checkpointer
    app.state.live_interview_graph = build_live_interview_graph(checkpointer=checkpointer)

    created_session_ids: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {other_token}"},
            ) as other_client:
                yield client, other_client, user_id, created_session_ids, checkpointer
    finally:
        for sid in created_session_ids:
            await checkpointer.adelete_thread(f"session:{sid}")
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id.in_([user_id, other_id])))
            await db.commit()
        await pool.close()


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    events: list[tuple[str, dict]] = []
    for frame in normalized.split("\n\n"):
        if not frame.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in frame.split("\n"):
            if not line or line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


async def _mock_post_interview_llm(_model_name, _messages, *, structured_schema=None, **_kw):
    if structured_schema is RubricGradingResult:
        return RubricGradingResult(
            rubric_scores=[
                PillarScore(pillar="Technical Accuracy", score=8.0, rationale="Good."),
                PillarScore(pillar="Architectural Depth", score=8.0, rationale="Solid."),
                PillarScore(pillar="Trade-off Analysis", score=8.0, rationale="Balanced."),
                PillarScore(pillar="Edge Cases & Reliability", score=8.0, rationale="Sound."),
                PillarScore(pillar="Communication Clarity", score=8.0, rationale="Clear."),
            ],
            question_grades=[
                QuestionGradeOutput(
                    question_index=0,
                    question_text="Explain caching trade-offs.",
                    score=8.0,
                    evidence_quote="We used Redis write-through caching",
                    whats_good="Clear trade-offs.",
                    whats_missing="Eviction metrics.",
                    how_to_improve="Mention LFU vs LRU hit rate.",
                    confidence="high",
                    confidence_reason="Concrete answer.",
                )
            ],
        )
    if structured_schema is OwnVoiceRewritesResult:
        return OwnVoiceRewritesResult(
            rewrites=[OwnVoiceRewriteItem(question_index=0, own_voice_rewrite="Rewritten answer.")]
        )
    if structured_schema is TranscriptAnnotationsResult:
        return TranscriptAnnotationsResult(segments=[])
    if structured_schema is RedFlagsResult:
        return RedFlagsResult(red_flags=[])
    if structured_schema is SynthesisResult:
        return SynthesisResult(
            areas_of_improvement=[
                AreaOfImprovement(
                    area="Eviction Policies",
                    priority="medium",
                    actionable_tip="Compare LRU vs LFU under skewed traffic.",
                )
            ],
            new_checklist_items=[],
        )
    raise AssertionError(f"Unexpected schema {structured_schema}")


@pytest.mark.asyncio
async def test_disconnect_after_session_ended_launches_eval_and_retry_keeps_partial() -> None:
    async with _app_with_checkpointer() as (client, other_client, _uid, created_ids, _cp):
        with patch(
            "app.api.sessions.ainvoke_with_retry_and_fallback",
            new=AsyncMock(side_effect=RuntimeError("skip titling")),
        ):
            create_resp = await client.post(
                "/api/sessions",
                json={
                    "modality": "text",
                    "eval_mode": "coach",
                    "round_type": "technical",
                    "persona": "friendly_peer",
                    "company_style": "none",
                    "candidate_level": "mid",
                    "target_level": "mid",
                    "adaptive_difficulty": False,
                    "length_preset": "sprint_10m",
                    "time_limit_sec": None,
                    "think_time_sec": 6,
                    "warmup_enabled": False,
                    "topic": "Distributed Caching",
                },
            )
        assert create_resp.status_code == 201
        sid = create_resp.json()["session_id"]
        created_ids.append(sid)

        plan = SessionPlanOutput(
            questions=[
                PlannedQuestion(
                    question="Explain caching trade-offs.",
                    competency="Technical Accuracy",
                    target_depth=3,
                ),
                PlannedQuestion(
                    question="How do you scale queues?",
                    competency="Architectural Depth",
                    target_depth=3,
                ),
                PlannedQuestion(
                    question="How do you handle failover?",
                    competency="Edge Cases & Reliability",
                    target_depth=3,
                ),
            ]
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(return_value=plan),
        ):
            start_resp = await client.post(f"/api/sessions/{sid}/start")
        assert start_resp.status_code == 200

        # Answer Q0 so attempted_core_questions == 1
        ans_dec = TurnDecision(
            turn_classification="answer",
            should_probe=False,
            difficulty_delta=0,
            interviewer_reply="How do you scale queues?",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(return_value=ans_dec),
        ):
            turn1 = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "We used Redis write-through caching."},
            )
        assert turn1.status_code == 200

        # Early exit: disconnect IMMEDIATELY after seeing `event: session_ended` (before `done`)!
        # BackgroundTasks must STILL launch post_interview_graph.
        with patch(
            "app.graphs.post_interview.nodes.ainvoke_with_retry_and_fallback",
            side_effect=_mock_post_interview_llm,
        ):
            saw_session_ended = False
            saw_done = False
            async with client.stream(
                "POST",
                f"/api/sessions/{sid}/turn",
                data={"action_type": "end_early"},
            ) as stream_resp:
                assert stream_resp.status_code == 200
                async for line in stream_resp.aiter_lines():
                    if line.startswith("event:") and "session_ended" in line:
                        saw_session_ended = True
                        break
                    if line.startswith("event:") and "done" in line:
                        saw_done = True

        assert saw_session_ended is True
        assert saw_done is False

        # BackgroundTasks ran post_interview_graph -> ended_early=True -> status="partial"
        detail_resp = await client.get(f"/api/sessions/{sid}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["status"] == "partial"
        assert detail["overall_score"] == 80
        assert detail["letter_grade"] == "B+"
        assert detail["report"] is not None

        # Ownership check on evaluation-stream & retry-evaluation
        other_stream = await other_client.get(f"/api/sessions/{sid}/evaluation-stream")
        assert other_stream.status_code == 404
        other_retry = await other_client.post(f"/api/sessions/{sid}/retry-evaluation")
        assert other_retry.status_code == 404

        # Simulate failure, then POST /retry-evaluation must read ended_early=True from checkpoint
        # via aget_tuple and preserve status == "partial" (NOT "completed")!
        async with async_session_maker() as db:
            db_sess = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == uuid.UUID(sid))
                )
            ).scalar_one()
            db_sess.status = "failed"
            await db.commit()

        # Verify evaluation-stream emits immediate `error` when status == "failed"
        failed_sse = await client.get(f"/api/sessions/{sid}/evaluation-stream")
        assert failed_sse.status_code == 200
        assert _parse_sse(failed_sse.text)[0][0] == "error"

        with patch(
            "app.graphs.post_interview.nodes.ainvoke_with_retry_and_fallback",
            side_effect=_mock_post_interview_llm,
        ):
            retry_resp = await client.post(f"/api/sessions/{sid}/retry-evaluation")
        assert retry_resp.status_code == 202
        assert retry_resp.json() == {"status": "evaluating"}

        retried_detail = (await client.get(f"/api/sessions/{sid}")).json()
        assert retried_detail["status"] == "partial"
        assert retried_detail["overall_score"] == 80


@pytest.mark.asyncio
async def test_evaluation_sse_replay_immediate_terminal_events_keepalive_and_orphan_recovery() -> (
    None
):
    async with _app_with_checkpointer() as (client, _other, user_id, _created, _cp):
        async with async_session_maker() as db:
            sess_eval = InterviewSession(
                user_id=user_id,
                target_role="Backend Engineer",
                title="Live Evaluating Session",
                status="evaluating",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
                evaluating_started_at=datetime.now(UTC),
            )
            sess_done = InterviewSession(
                user_id=user_id,
                target_role="Backend Engineer",
                title="Already Completed Session",
                status="completed",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
                overall_score=91,
                letter_grade="A",
            )
            sess_zero_partial = InterviewSession(
                user_id=user_id,
                target_role="Backend Engineer",
                title="Zero Core Attempted Partial",
                status="partial",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
                attempted_core_questions=0,
            )
            sess_orphan_old = InterviewSession(
                user_id=user_id,
                target_role="Backend Engineer",
                title="Stuck >5m Orphan",
                status="evaluating",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
                evaluating_started_at=datetime.now(UTC) - timedelta(minutes=6),
            )
            sess_orphan_fresh = InterviewSession(
                user_id=user_id,
                target_role="Backend Engineer",
                title="Fresh Evaluating Session",
                status="evaluating",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
                evaluating_started_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            db.add_all(
                [sess_eval, sess_done, sess_zero_partial, sess_orphan_old, sess_orphan_fresh]
            )
            await db.flush()

            db.add(
                SessionReport(
                    session_id=sess_done.id,
                    rubric_scores=[],
                    question_evaluations=[],
                    annotated_transcript=[],
                    red_flags=[],
                    areas_of_improvement=[],
                )
            )
            await db.commit()

            eval_id = sess_eval.id
            done_id = sess_done.id
            zero_partial_id = sess_zero_partial.id
            orphan_old_id = sess_orphan_old.id
            orphan_fresh_id = sess_orphan_fresh.id

        # 1. Completed session with report -> immediate `complete`
        done_sse = await client.get(f"/api/sessions/{done_id}/evaluation-stream")
        assert done_sse.status_code == 200
        done_events = _parse_sse(done_sse.text)
        assert done_events == [
            (
                "complete",
                {"session_id": str(done_id), "overall_score": 91, "letter_grade": "A"},
            )
        ]

        # 2. Partial session with NO report (0 attempted) -> immediate `error`
        zero_sse = await client.get(f"/api/sessions/{zero_partial_id}/evaluation-stream")
        assert zero_sse.status_code == 200
        zero_events = _parse_sse(zero_sse.text)
        assert len(zero_events) == 1
        assert zero_events[0][0] == "error"

        # 3. Late connect replays buffered progress events, emits : keepalive, then live complete
        evaluation_bus.reset_session(eval_id)
        evaluation_bus.publish_progress(eval_id, "audio_delivery", "Step 1", target_percent=12)
        evaluation_bus.publish_progress(eval_id, "rubric_grading", "Step 2")

        async def _finish_after_delay() -> None:
            await asyncio.sleep(0.12)
            evaluation_bus.publish_progress(eval_id, "synthesizing", "Step 3", target_percent=92)
            evaluation_bus.publish(
                eval_id,
                "complete",
                {"session_id": str(eval_id), "overall_score": 88, "letter_grade": "A"},
            )

        with patch.object(sse_module, "KEEPALIVE_INTERVAL_SEC", 0.04):
            emitter = asyncio.create_task(_finish_after_delay())
            live_sse = await client.get(f"/api/sessions/{eval_id}/evaluation-stream")
            await emitter

        assert live_sse.status_code == 200
        assert ": keepalive" in live_sse.text
        parsed_live = _parse_sse(live_sse.text)
        assert [ev[1].get("step") or ev[0] for ev in parsed_live] == [
            "audio_delivery",
            "rubric_grading",
            "synthesizing",
            "complete",
        ]

        # 4. Orphan recovery after >5 minutes marks old stuck session as `failed`, leaves fresh one
        recovered_count = await recover_orphaned_evaluations()
        assert recovered_count >= 1
        async with async_session_maker() as db:
            old_row = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == orphan_old_id)
                )
            ).scalar_one()
            fresh_row = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == orphan_fresh_id)
                )
            ).scalar_one()
            assert old_row.status == "failed"
            assert fresh_row.status == "evaluating"


@pytest.mark.asyncio
async def test_unhandled_evaluation_failure_sets_failed_status_and_emits_error() -> None:
    async with _app_with_checkpointer() as (client, _other, user_id, _created, _cp):
        async with async_session_maker() as db:
            sess = InterviewSession(
                user_id=user_id,
                target_role="Backend Engineer",
                title="Failing Evaluation",
                status="evaluating",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
                attempted_core_questions=1,
                question_plan=[
                    {
                        "index": 0,
                        "question": "Explain consistency.",
                        "competency": "Technical Accuracy",
                        "target_depth": 3,
                    }
                ],
                evaluating_started_at=datetime.now(UTC),
            )
            db.add(sess)
            await db.flush()
            db.add(
                SessionTurn(
                    session_id=sess.id,
                    turn_index=0,
                    phase="core",
                    question_index=0,
                    speaker="candidate",
                    action_type="answer",
                    transcript="Strong consistency via Raft.",
                )
            )
            await db.commit()
            sid = sess.id

        evaluation_bus.reset_session(sid)
        with patch(
            "app.graphs.post_interview.nodes.ainvoke_with_retry_and_fallback",
            side_effect=RuntimeError("Boom inside specialist"),
        ):
            await run_post_interview_evaluation(sid, ended_early=False)

        detail = (await client.get(f"/api/sessions/{sid}")).json()
        assert detail["status"] == "failed"

        sse_resp = await client.get(f"/api/sessions/{sid}/evaluation-stream")
        assert sse_resp.status_code == 200
        assert _parse_sse(sse_resp.text)[0][0] == "error"

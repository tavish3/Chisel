import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_google_genai.chat_models import GoogleRateLimitError
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.models import InterviewSession, SessionTurn, User
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.graphs.live_interview.nodes import _sanitize_tts_text, current_question_text
from app.graphs.live_interview.state import (
    ClosingTurnDecision,
    PlannedQuestion,
    SessionPlanOutput,
    TurnDecision,
)
from app.main import app


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


@asynccontextmanager
async def _live_app_client():
    """Create a test user, attach real Postgres checkpointer graph to app.state, and clean up."""
    email = f"phase2-live-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user = User(
            email=email,
            password_hash=hash_password("testpassword123"),
            display_name="Live Graph Tester",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        user_id = user.id

    token = create_access_token(user_id)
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
        with patch("app.api.sessions.run_post_interview_evaluation", new=AsyncMock()):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {token}"},
            ) as client:
                yield client, user_id, created_session_ids, checkpointer
    finally:
        for sid in created_session_ids:
            await checkpointer.adelete_thread(f"session:{sid}")
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id == user_id))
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


def _sample_plan(n: int = 3) -> SessionPlanOutput:
    return SessionPlanOutput(
        questions=[
            PlannedQuestion(
                question=f"Core Question {i}: Explain trade-off {i}.",
                competency=f"Competency {i}",
                target_depth=3,
            )
            for i in range(n)
        ]
    )


async def _create_session(
    client: AsyncClient,
    created_ids: list[str],
    *,
    eval_mode: str = "coach",
    warmup_enabled: bool = False,
    adaptive_difficulty: bool = True,
    length_preset: str = "sprint_10m",
) -> str:
    with patch(
        "app.api.sessions.ainvoke_with_retry",
        new=AsyncMock(side_effect=RuntimeError("skip titling llm")),
    ):
        resp = await client.post(
            "/api/sessions",
            json={
                "modality": "text",
                "eval_mode": eval_mode,
                "round_type": "technical",
                "persona": "friendly_peer",
                "company_style": "none",
                "candidate_level": "mid",
                "target_level": "mid",
                "adaptive_difficulty": adaptive_difficulty,
                "length_preset": length_preset,
                "time_limit_sec": None,
                "think_time_sec": 6,
                "warmup_enabled": warmup_enabled,
                "topic": "Backend Distributed Systems",
            },
        )
    assert resp.status_code == 201
    sid = resp.json()["session_id"]
    created_ids.append(sid)
    return sid


def test_current_question_text_helper_safety() -> None:
    base_state = {
        "phase": "warmup",
        "current_question_index": -1,
        "current_probe_count": 0,
        "question_plan": [
            {"index": 0, "question": "Core Q0", "competency": "Arch", "target_depth": 3},
            {"index": 1, "question": "Core Q1", "competency": "Perf", "target_depth": 3},
        ],
        "messages": [
            {"role": "interviewer", "action_type": "question", "content": "Warmup prompt"},
            {"role": "interviewer", "action_type": "hint", "content": "Warmup hint"},
        ],
        "latest_interviewer_reply": "Warmup hint",
    }
    # Must NOT index question_plan[-1] ("Core Q1") and must NOT return "Warmup hint"
    assert current_question_text(base_state) == "Warmup prompt"  # type: ignore[arg-type]

    # Closing phase with prior hint must return latest closing question, not hint or plan[-1]
    closing_state = {
        **base_state,
        "phase": "closing",
        "current_question_index": -1,
        "messages": [
            {"role": "interviewer", "action_type": "question", "content": "Questions for us?"},
            {"role": "interviewer", "action_type": "hint", "content": "Ask about roadmap"},
        ],
    }
    assert current_question_text(closing_state) == "Questions for us?"  # type: ignore[arg-type]

    # Core phase with active probe (>0) targets active probe, not base question or hint
    probed_core_state = {
        **base_state,
        "phase": "core",
        "current_question_index": 0,
        "current_probe_count": 1,
        "messages": [
            {"role": "interviewer", "action_type": "question", "content": "Core Q0"},
            {"role": "interviewer", "action_type": "probe", "content": "Active Probe 1"},
            {"role": "interviewer", "action_type": "hint", "content": "Probe hint"},
        ],
    }
    assert current_question_text(probed_core_state) == "Active Probe 1"  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_start_idempotency_guards_pause_resume_and_early_exit() -> None:
    async with _live_app_client() as (client, _uid, created_ids, _cp):
        # Test Exam mode hint -> 422, non-in_progress -> 409, and 0-attempted early exit
        sid = await _create_session(
            client, created_ids, eval_mode="exam", warmup_enabled=True
        )

        # Before /start -> /turn returns 409
        pre_turn = await client.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "answer", "text": "Early"},
        )
        assert pre_turn.status_code == 409

        # /start invokes plan_session once and persists turn 0
        plan_mock = AsyncMock(return_value=_sample_plan(3))
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=plan_mock,
        ):
            start1 = await client.post(f"/api/sessions/{sid}/start")
        assert start1.status_code == 200
        assert plan_mock.await_count == 1
        events1 = _parse_sse(start1.text)
        assert [e[0] for e in events1] == ["interviewer_text", "done"]
        assert events1[0][1]["phase"] == "warmup"
        assert events1[0][1]["question_index"] == -1

        # Second /start is idempotent and does NOT call LLM again
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=AssertionError("Must not re-run plan_session")),
        ):
            start2 = await client.post(f"/api/sessions/{sid}/start")
        assert start2.status_code == 200
        events2 = _parse_sse(start2.text)
        assert events2[0][1]["text"] == events1[0][1]["text"]

        # Exam Mode hint -> 422
        exam_hint = await client.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "hint"},
        )
        assert exam_hint.status_code == 422

        # Answer warmup -> transitions to core index 0 (attempted_core_questions still 0!)
        warmup_decision = TurnDecision(
            turn_classification="answer",
            clarification_quality="none",
            should_probe=False,
            difficulty_delta=0,
            coach_feedback="Should be stripped in exam mode",
            interviewer_reply="Great intro. Core Question 0: Explain trade-off 0.",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=warmup_decision),
        ):
            warmup_turn = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "I build backend systems."},
            )
        assert warmup_turn.status_code == 200
        w_events = _parse_sse(warmup_turn.text)
        # Exam mode never emits coach_feedback
        assert all(name != "coach_feedback" for name, _ in w_events)
        assert dict(w_events)["done"]["current_phase"] == "core"
        assert dict(w_events)["done"]["current_question_index"] == 0

        # Pause -> 200, /turn while paused -> 409, Home paused banner -> visible, Resume -> 200
        pause_resp = await client.post(f"/api/sessions/{sid}/pause")
        assert pause_resp.status_code == 200
        assert pause_resp.json() == {"status": "paused"}

        paused_list = await client.get("/api/sessions?status=paused")
        assert paused_list.status_code == 200
        assert any(item["id"] == sid for item in paused_list.json()["items"])

        paused_turn = await client.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "answer", "text": "While paused"},
        )
        assert paused_turn.status_code == 409

        resume_resp = await client.post(f"/api/sessions/{sid}/resume")
        assert resume_resp.status_code == 200
        assert resume_resp.json()["status"] == "in_progress"
        assert resume_resp.json()["last_interviewer_turn"]["question_index"] == 0

        # End Early with 0 core questions attempted -> status="partial", has_report=false,
        # and NO interviewer_text emitted!
        end_resp = await client.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "end_early"},
        )
        assert end_resp.status_code == 200
        end_events = _parse_sse(end_resp.text)
        assert all(name != "interviewer_text" for name, _ in end_events)
        end_map = dict(end_events)
        assert end_map["session_ended"] == {"status": "partial", "has_report": False}
        assert end_map["done"]["current_phase"] == "finished"


@pytest.mark.asyncio
async def test_probing_cap_clarify_cap_timeout_adaptive_and_closing_flow() -> None:
    async with _live_app_client() as (client, _uid, created_ids, _cp):
        sid = await _create_session(
            client, created_ids, eval_mode="coach", warmup_enabled=False, adaptive_difficulty=True
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=_sample_plan(3)),
        ):
            await client.post(f"/api/sessions/{sid}/start")

        # Clarifying question #1 (smart) and #2 (neutral)
        c1 = TurnDecision(
            turn_classification="clarifying_question",
            clarification_quality="smart",
            should_probe=False,
            difficulty_delta=0,
            coach_feedback="Good scoping question.",
            interviewer_reply="Assume 10k writes per second.",
        )
        c2 = TurnDecision(
            turn_classification="clarifying_question",
            clarification_quality="neutral",
            should_probe=False,
            difficulty_delta=0,
            interviewer_reply="Yes, single region.",
        )
        # 3rd clarification must be deterministically capped without advancing
        c3 = TurnDecision(
            turn_classification="clarifying_question",
            clarification_quality="smart",
            should_probe=False,
            difficulty_delta=0,
            interviewer_reply="Should be ignored by deterministic clarify cap.",
        )
        for idx, decision in enumerate((c1, c2, c3), start=1):
            with patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
                new=AsyncMock(return_value=decision),
            ):
                r = await client.post(
                    f"/api/sessions/{sid}/turn",
                    data={"action_type": "answer", "text": f"Clarify {idx}?"},
                )
            ev_map = dict(_parse_sse(r.text))
            assert ev_map["done"]["current_question_index"] == 0

        detail_after_clarify = (await client.get(f"/api/sessions/{sid}")).json()
        assert detail_after_clarify["attempted_core_questions"] == 0
        assert detail_after_clarify["turns"][-2]["clarification_quality"] == "neutral"

        # Coach Hint & Rephrase on Q0 (no candidate append, +1 turn each)
        class FakeTextResp:
            def __init__(self, content: str) -> None:
                self.content = content

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=FakeTextResp("Consider write amplification.")),
        ):
            hint_r = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "hint", "scratchpad_snapshot": "notes"},
            )
        assert hint_r.status_code == 200

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=FakeTextResp("In other words, explain trade-off 0.")),
        ):
            rephrase_r = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "rephrase"},
            )
        assert rephrase_r.status_code == 200

        # Answer Q0 -> Probe 1 -> Probe 2 -> 3rd should_probe=True capped + adaptive rewrite Q1
        a0 = TurnDecision(
            turn_classification="answer",
            should_probe=True,
            difficulty_delta=0,
            coach_feedback="Dig deeper into durability.",
            interviewer_reply="How do you handle WAL fsync latency?",
        )
        p1 = TurnDecision(
            turn_classification="answer",
            should_probe=True,
            difficulty_delta=0,
            interviewer_reply="What about replication lag?",
        )
        # 3rd probe attempt MUST be overridden -> advances to Q1 with adapted_next_question
        p2_override = TurnDecision(
            turn_classification="answer",
            should_probe=True,
            difficulty_delta=1,
            interviewer_reply="PROBE TEXT MUST NOT BE EMITTED",
            adapted_next_question="Escalated Core Question 1: Multi-region consensus.",
        )
        for payload in (a0, p1, p2_override):
            with patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
                new=AsyncMock(return_value=payload),
            ):
                resp = await client.post(
                    f"/api/sessions/{sid}/turn",
                    data={"action_type": "answer", "text": "Detailed answer"},
                )
            events = dict(_parse_sse(resp.text))

        assert "PROBE TEXT MUST NOT BE EMITTED" not in events["interviewer_text"]["text"]
        assert "Escalated Core Question 1" in events["interviewer_text"]["text"]
        assert events["done"]["current_question_index"] == 1
        assert events["done"]["difficulty_level"] == 4

        # Answer Q1 with timed_out=True -> no probing, advances to Q2
        timed_out_decision = TurnDecision(
            turn_classification="answer",
            should_probe=True,
            difficulty_delta=0,
            interviewer_reply="Ignored probe on timeout",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=timed_out_decision),
        ):
            to_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Partial answer...", "timed_out": "true"},
            )
        to_events = dict(_parse_sse(to_resp.text))
        assert to_events["done"]["current_phase"] == "core"
        assert to_events["done"]["current_question_index"] == 2
        assert "Ignored probe on timeout" not in to_events["interviewer_text"]["text"]

        # Answer Q2 -> transitions to closing (index -1)
        finish_core = TurnDecision(
            turn_classification="answer",
            should_probe=False,
            difficulty_delta=0,
            interviewer_reply="Thanks! Any questions for us?",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=finish_core),
        ):
            q2_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Final core answer."},
            )
        q2_events = dict(_parse_sse(q2_resp.text))
        assert q2_events["done"]["current_phase"] == "closing"
        assert q2_events["done"]["current_question_index"] == -1

        # Closing phase: 2 closing questions -> 2nd delivers answer + goodbye and ends session
        cq1 = ClosingTurnDecision(
            turn_classification="closing_question",
            interviewer_reply="Great question — our team ships weekly. Anything else?",
            coach_feedback="Good team question.",
        )
        cq2 = ClosingTurnDecision(
            turn_classification="closing_question",
            interviewer_reply="We measure p99 latency and error budgets. Thanks for interviewing!",
            coach_feedback="Strong wrap-up question.",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=cq1),
        ):
            r_cq1 = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "How does your team deploy?"},
            )
        ev_cq1 = dict(_parse_sse(r_cq1.text))
        assert "session_ended" not in ev_cq1
        assert ev_cq1["done"]["current_phase"] == "closing"

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=cq2),
        ):
            r_cq2 = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "How do you measure reliability?"},
            )
        ev_cq2 = dict(_parse_sse(r_cq2.text))
        assert ev_cq2["session_ended"] == {"status": "evaluating", "has_report": True}
        assert ev_cq2["done"]["current_phase"] == "finished"
        assert "p99 latency" in ev_cq2["interviewer_text"]["text"]

        # Verify persisted closing turns have question_index=-1 and clarification_quality=None
        final_detail = (await client.get(f"/api/sessions/{sid}")).json()
        assert final_detail["hints_used_count"] == 1
        assert final_detail["attempted_core_questions"] == 3
        assert final_detail["question_plan"][1]["question"].startswith("Escalated Core Question 1")
        closing_turns = [t for t in final_detail["turns"] if t["phase"] == "closing"]
        assert all(t["question_index"] == -1 for t in closing_turns)
        assert all(t["clarification_quality"] is None for t in closing_turns)


@pytest.mark.asyncio
async def test_probed_then_early_exit_crash_recovery_and_concurrent_lock() -> None:
    async with _live_app_client() as (client, _uid, created_ids, _cp):
        sid = await _create_session(client, created_ids, eval_mode="coach", warmup_enabled=False)
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=_sample_plan(3)),
        ):
            await client.post(f"/api/sessions/{sid}/start")

        # Answer Q0 with probe -> attempted_core_questions == 1
        probed_ans = TurnDecision(
            turn_classification="answer",
            should_probe=True,
            difficulty_delta=0,
            coach_feedback="Good start.",
            interviewer_reply="Can you give a concrete metric?",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=probed_ans),
        ):
            r1 = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "We reduced latency."},
            )
        assert r1.status_code == 200

        # Simulate partial-turn crash: checkpoint resumed & appended +2 messages,
        # but DB session_turns did NOT yet persist them.
        graph = app.state.live_interview_graph
        config = {"configurable": {"thread_id": f"session:{sid}"}}
        from langgraph.types import Command

        crash_decision = TurnDecision(
            turn_classification="answer",
            should_probe=False,
            difficulty_delta=0,
            coach_feedback="Recovered coach feedback.",
            interviewer_reply="Recovered next question: Core Question 1.",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=crash_decision),
        ):
            await graph.ainvoke(
                Command(
                    resume={
                        "text": "Latency dropped 40ms to 12ms.",
                        "action_type": "answer",
                        "audio_path": None,
                        "duration_sec": None,
                        "scratchpad_snapshot": None,
                        "timed_out": False,
                    }
                ),
                config=config,
            )

        # Retry /turn must reconcile losslessly WITHOUT re-calling LLM
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=AssertionError("Crash recovery must NOT re-call LLM")),
        ):
            rec_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Latency dropped 40ms to 12ms."},
            )
        assert rec_resp.status_code == 200
        rec_events = dict(_parse_sse(rec_resp.text))
        assert rec_events["coach_feedback"]["feedback"] == "Recovered coach feedback."
        assert "Recovered next question" in rec_events["interviewer_text"]["text"]

        async with async_session_maker() as db:
            turns = (
                await db.execute(
                    select(SessionTurn)
                    .where(SessionTurn.session_id == uuid.UUID(sid))
                    .order_by(SessionTurn.turn_index)
                )
            ).scalars().all()
            assert [t.turn_index for t in turns] == [0, 1, 2, 3, 4]

        # Test concurrent duplicate submission -> 409
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def slow_llm(*_args, **_kwargs):
            entered.set()
            await gate.wait()
            return TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=0,
                interviewer_reply="Next question.",
            )

        with patch("app.graphs.live_interview.nodes.ainvoke_with_retry", new=slow_llm):
            first_task = asyncio.create_task(
                client.post(
                    f"/api/sessions/{sid}/turn",
                    data={"action_type": "answer", "text": "Slow turn"},
                )
            )
            await entered.wait()
            dup_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Duplicate turn"},
            )
            assert dup_resp.status_code == 409
            gate.set()
            first_resp = await first_task
            assert first_resp.status_code == 200

        # Probed-then-quit Early Exit -> status="evaluating", has_report=True, NO interviewer_text
        quit_resp = await client.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "end_early"},
        )
        assert quit_resp.status_code == 200
        quit_events = _parse_sse(quit_resp.text)
        assert all(name != "interviewer_text" for name, _ in quit_events)
        assert dict(quit_events)["session_ended"] == {"status": "evaluating", "has_report": True}

        async with async_session_maker() as db:
            sess = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == uuid.UUID(sid))
                )
            ).scalar_one()
            assert sess.status == "evaluating"
            assert sess.evaluating_started_at is not None
            assert sess.attempted_core_questions >= 1


@pytest.mark.asyncio
async def test_closing_done_fixed_difficulty_and_hint_rephrase_end_early_recovery() -> None:
    async with _live_app_client() as (client, _uid, created_ids, _cp):
        sid = await _create_session(
            client, created_ids, eval_mode="coach", warmup_enabled=False, adaptive_difficulty=False
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=_sample_plan(3)),
        ):
            await client.post(f"/api/sessions/{sid}/start")

        graph = app.state.live_interview_graph
        config = {"configurable": {"thread_id": f"session:{sid}"}}
        from langgraph.types import Command

        # Simulate crash during hint (+1 message in checkpoint, 0 new in DB)
        class FakeTextResp:
            def __init__(self, content: str) -> None:
                self.content = content

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=FakeTextResp("Recovered hint text.")),
        ):
            await graph.ainvoke(
                Command(
                    resume={
                        "text": "",
                        "action_type": "hint",
                        "audio_path": None,
                        "duration_sec": None,
                        "scratchpad_snapshot": None,
                        "timed_out": False,
                    }
                ),
                config=config,
            )

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=AssertionError("Must not re-run hint LLM")),
        ):
            hint_rec = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "hint"},
            )
        assert hint_rec.status_code == 200
        assert dict(_parse_sse(hint_rec.text))["interviewer_text"]["text"] == "Recovered hint text."

        # Simulate crash during rephrase (+1 message in checkpoint, 0 new in DB)
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=FakeTextResp("Recovered rephrase text.")),
        ):
            await graph.ainvoke(
                Command(
                    resume={
                        "text": "",
                        "action_type": "rephrase",
                        "audio_path": None,
                        "duration_sec": None,
                        "scratchpad_snapshot": None,
                        "timed_out": False,
                    }
                ),
                config=config,
            )

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=AssertionError("Must not re-run rephrase LLM")),
        ):
            rephrase_rec = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "rephrase"},
            )
        assert rephrase_rec.status_code == 200
        assert (
            dict(_parse_sse(rephrase_rec.text))["interviewer_text"]["text"]
            == "Recovered rephrase text."
        )

        # Fixed difficulty ignores difficulty_delta across all 3 core questions -> closing
        for q_idx in range(3):
            adv = TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=1,
                interviewer_reply=(
                    "Thanks. Any questions for us?"
                    if q_idx == 2
                    else f"Moving to question {q_idx + 1}."
                ),
                adapted_next_question="Should never overwrite plan",
            )
            with patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
                new=AsyncMock(return_value=adv),
            ):
                adv_resp = await client.post(
                    f"/api/sessions/{sid}/turn",
                    data={"action_type": "answer", "text": f"Here is my answer {q_idx}."},
                )
            adv_map = dict(_parse_sse(adv_resp.text))
            assert adv_map["done"]["difficulty_level"] == 3
        assert adv_map["done"]["current_phase"] == "closing"
        detail_fixed = (await client.get(f"/api/sessions/{sid}")).json()
        assert all(
            "Should never overwrite plan" not in q["question"]
            for q in detail_fixed["question_plan"]
        )

        # closing_done delivers goodbye and finalizes without a 3rd turn
        done_dec = ClosingTurnDecision(
            turn_classification="closing_done",
            interviewer_reply="Thanks for your time today, goodbye!",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=done_dec),
        ):
            close_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "No questions, thank you."},
            )
        close_map = dict(_parse_sse(close_resp.text))
        assert close_map["interviewer_text"]["text"] == "Thanks for your time today, goodbye!"
        assert close_map["session_ended"] == {"status": "evaluating", "has_report": True}
        assert close_map["done"]["current_phase"] == "finished"

        # Second session: crash during end_early -> recovery must NOT emit interviewer_text
        sid2 = await _create_session(client, created_ids, eval_mode="coach", warmup_enabled=False)
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=_sample_plan(1)),
        ):
            await client.post(f"/api/sessions/{sid2}/start")

        await graph.ainvoke(
            Command(
                resume={
                    "text": "",
                    "action_type": "end_early",
                    "audio_path": None,
                    "duration_sec": None,
                    "scratchpad_snapshot": None,
                    "timed_out": False,
                }
            ),
            config={"configurable": {"thread_id": f"session:{sid2}"}},
        )
        rec_end = await client.post(
            f"/api/sessions/{sid2}/turn",
            data={"action_type": "end_early"},
        )
        rec_end_events = _parse_sse(rec_end.text)
        assert all(name != "interviewer_text" for name, _ in rec_end_events)
        assert dict(rec_end_events)["session_ended"] == {"status": "partial", "has_report": False}


@pytest.mark.asyncio
async def test_flash_lite_thinking_levels_tts_sanitization_and_429_turn_recovery() -> None:
    # Verify coach_feedback is emitted after interviewer_reply with candidate-facing description
    for schema_cls in (TurnDecision, ClosingTurnDecision):
        keys = list(schema_cls.model_json_schema()["properties"].keys())
        assert keys.index("interviewer_reply") < keys.index("coach_feedback")
        fb_desc = schema_cls.model_json_schema()["properties"]["coach_feedback"]["description"]
        assert "second person" in fb_desc
        assert "Never refer to 'the candidate'" in fb_desc

    # 1. TTS & XML tag hygiene strips backticks/bold/headings & prompt delimiter tags cleanly
    raw_tts = "### Approach\nUse `singleflight` and **TTL jitter** — ```python\nx=1\n```"
    assert _sanitize_tts_text(raw_tts) == "Approach\nUse singleflight and TTL jitter — x=1"
    leaked = (
        "In <candidate_answer>your answer</candidate_answer> and "
        "<scratchpad>notes</scratchpad>, latency < 10ms."
    )
    assert _sanitize_tts_text(leaked) == "In your answer and notes, latency < 10ms."

    async with _live_app_client() as (client, _uid, created_ids, _cp):
        sid = await _create_session(
            client,
            created_ids,
            eval_mode="coach",
            warmup_enabled=True,
            adaptive_difficulty=True,
        )

        observed_levels: list[tuple[str, str]] = []

        async def track_plan(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("plan", thinking_level))
            assert "<interview_topic>" in messages[1].content
            return _sample_plan(2)

        with patch("app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_plan):
            start_resp = await client.post(f"/api/sessions/{sid}/start")
        assert start_resp.status_code == 200

        # Warmup -> thinking_level="low"
        async def track_warmup(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("warmup", thinking_level))
            assert "<candidate_answer>" in messages[1].content
            return TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=0,
                interviewer_reply="Thanks! Core Question 0: Explain **trade-off** `0`.",
            )

        with patch("app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_warmup):
            w_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "I build backend systems."},
            )
        w_events = dict(_parse_sse(w_resp.text))
        assert "**" not in w_events["interviewer_text"]["text"]
        assert "`" not in w_events["interviewer_text"]["text"]

        # Hint -> thinking_level="low", Rephrase -> thinking_level="minimal"
        class FakeText:
            def __init__(self, content: str) -> None:
                self.content = content

        async def track_hint(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("hint", thinking_level))
            assert "directly in second person" in messages[0].content
            assert "NEVER refer to 'the candidate'" in messages[0].content
            assert "<scratchpad>" in messages[1].content
            return FakeText(
                "Consider `p99` **latency** from <candidate_answer>your answer</candidate_answer>."
            )

        with patch("app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_hint):
            h_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "hint", "scratchpad_snapshot": "SELECT 1;"},
            )
        assert (
            dict(_parse_sse(h_resp.text))["interviewer_text"]["text"]
            == "Consider p99 latency from your answer."
        )

        async def track_rephrase(_messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("rephrase", thinking_level))
            return FakeText("Rephrased: explain **trade-off** 0.")

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_rephrase
        ):
            r_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "rephrase"},
            )
        assert dict(_parse_sse(r_resp.text))["interviewer_text"]["text"] == (
            "Rephrased: explain trade-off 0."
        )

        # Terminal 429 during /turn emits SSE error 503 WITHOUT mutating DB or checkpoint parity!
        turns_before = len((await client.get(f"/api/sessions/{sid}")).json()["turns"])
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=GoogleRateLimitError("429 RESOURCE_EXHAUSTED")),
        ):
            err_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Answer interrupted by 429."},
            )
        assert err_resp.status_code == 200
        err_events = _parse_sse(err_resp.text)
        assert err_events[0][0] == "error"
        assert err_events[0][1]["status"] == 503
        assert err_events[0][1]["retryable"] is True

        detail_after_429 = (await client.get(f"/api/sessions/{sid}")).json()
        assert len(detail_after_429["turns"]) == turns_before
        assert detail_after_429["current_question_index"] == 0

        # Retrying the same turn succeeds cleanly on core ("medium") & strips XML tags in feedback
        async def track_core_normal(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("core_normal", thinking_level))
            assert "directly TO the candidate" in messages[0].content
            assert "NEVER refer to 'the candidate' in third person" in messages[0].content
            return TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=0,
                coach_feedback="Good <candidate_answer>answer</candidate_answer>.",
                interviewer_reply="Next: Core Question 1.",
            )

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_core_normal
        ):
            ok_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Recovered answer for Q0."},
            )
        ok_events = dict(_parse_sse(ok_resp.text))
        assert ok_events["coach_feedback"]["feedback"] == "Good answer."
        assert ok_events["done"]["current_question_index"] == 1

        # Timed-out core turn -> thinking_level="low", sends shared scratchpad to LLM
        async def track_core_timeout(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("core_timeout", thinking_level))
            assert "<scratchpad>" in messages[0].content
            assert "CREATE INDEX idx ON items(id);" in messages[1].content
            return TurnDecision(
                turn_classification="answer",
                should_probe=True,
                difficulty_delta=1,
                coach_feedback="Tighten intro on timeout.",
                interviewer_reply="Should be ignored on timeout.",
            )

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_core_timeout
        ):
            to_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={
                    "action_type": "answer",
                    "text": "Partial answer",
                    "timed_out": "true",
                    "scratchpad_snapshot": "CREATE INDEX idx ON items(id);",
                },
            )
        to_events = dict(_parse_sse(to_resp.text))
        assert to_events["done"]["current_phase"] == "core"
        assert to_events["done"]["current_question_index"] == 2
        assert to_events["done"]["difficulty_level"] == 3
        assert to_events["coach_feedback"]["feedback"] == "Tighten intro on timeout."

        # Answer Q2 -> preserves prior shared scratchpad in history & transitions to closing
        async def track_core_q2(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("core_q2", thinking_level))
            assert "[Shared Scratchpad]:" in messages[1].content
            assert "CREATE INDEX idx ON items(id);" in messages[1].content
            return TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=0,
                interviewer_reply="Any questions for us?",
            )

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_core_q2
        ):
            q2_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "Q2 answer."},
            )
        assert dict(_parse_sse(q2_resp.text))["done"]["current_phase"] == "closing"

        # Closing -> thinking_level="low"
        async def track_closing(messages, *, thinking_level, structured_schema=None, **_kw):
            observed_levels.append(("closing", thinking_level))
            assert "directly TO the candidate" in messages[0].content
            assert "NEVER refer to 'the candidate' in third person" in messages[0].content
            return ClosingTurnDecision(
                turn_classification="closing_done",
                interviewer_reply="Thanks for **joining**, goodbye!",
            )

        with patch("app.graphs.live_interview.nodes.ainvoke_with_retry", side_effect=track_closing):
            c_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "No questions, thank you!"},
            )
        c_events = dict(_parse_sse(c_resp.text))
        assert c_events["interviewer_text"]["text"] == "Thanks for joining, goodbye!"
        assert c_events["done"]["current_phase"] == "finished"

        assert observed_levels == [
            ("plan", "medium"),
            ("warmup", "low"),
            ("hint", "low"),
            ("rephrase", "minimal"),
            ("core_normal", "medium"),
            ("core_timeout", "low"),
            ("core_q2", "medium"),
            ("closing", "low"),
        ]


@pytest.mark.asyncio
async def test_failed_turn_does_not_replay_stale_pending_input() -> None:
    async with _live_app_client() as (client, _uid, created_ids, _cp):
        sid = await _create_session(client, created_ids, eval_mode="coach", warmup_enabled=False)
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(return_value=_sample_plan(2)),
        ):
            await client.post(f"/api/sessions/{sid}/start")

        class ServiceUnavailableError(Exception):
            status_code = 503

        # 1. Fail Q0 answer with 503 UNAVAILABLE (distinct from 429 rate limit)
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=ServiceUnavailableError("503 UNAVAILABLE")),
        ):
            fail_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "STALE_FAILED_ANSWER"},
            )
        assert fail_resp.status_code == 200
        fail_events = _parse_sse(fail_resp.text)
        assert fail_events[0][0] == "error"
        assert fail_events[0][1]["status"] == 503
        assert "temporarily unavailable" in fail_events[0][1]["message"].lower()
        assert "rate limit" not in fail_events[0][1]["message"].lower()

        snap = await app.state.live_interview_graph.aget_state(
            {"configurable": {"thread_id": f"session:{sid}"}}
        )
        assert "evaluate_turn_and_route" in snap.next
        assert snap.values["pending_turn_input"]["text"] == "STALE_FAILED_ANSWER"

        # 2. Retry with edited answer -> LLM must receive NEW text, not STALE_FAILED_ANSWER
        async def check_edited_answer(messages, **_kw):
            assert "UPDATED_RETRY_ANSWER" in messages[1].content
            assert "STALE_FAILED_ANSWER" not in messages[1].content
            return TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=0,
                interviewer_reply="Next: Core Question 1.",
            )

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            side_effect=check_edited_answer,
        ):
            edited_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "UPDATED_RETRY_ANSWER"},
            )
        assert edited_resp.status_code == 200
        edited_events = dict(_parse_sse(edited_resp.text))
        assert edited_events["done"]["current_question_index"] == 1

        # 3. Fail Q1 answer with 503, then send end_early -> must exit immediately with NO LLM call
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=ServiceUnavailableError("503 UNAVAILABLE")),
        ):
            fail_q1 = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "text": "STALE_Q1_ANSWER"},
            )
        assert _parse_sse(fail_q1.text)[0][0] == "error"

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=AssertionError("end_early must not replay stale answer!")),
        ):
            end_resp = await client.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "end_early"},
            )
        assert end_resp.status_code == 200
        end_events = _parse_sse(end_resp.text)
        assert all(name != "interviewer_text" for name, _ in end_events)
        assert dict(end_events)["session_ended"] == {"status": "evaluating", "has_report": True}
        assert dict(end_events)["done"]["current_phase"] == "finished"


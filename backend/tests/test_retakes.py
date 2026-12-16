import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.storage import storage_provider
from app.db.models import InterviewSession, SessionReport, SessionTurn, User
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.graphs.live_interview.state import PlannedQuestion, SessionPlanOutput, TurnDecision
from app.graphs.post_interview.graph import run_post_interview_evaluation
from app.main import app
from app.schemas.report import (
    AreaOfImprovement,
    ChecklistSuggestion,
    OwnVoiceRewriteItem,
    OwnVoiceRewritesResult,
    PillarScore,
    QuestionGradeOutput,
    RedFlagsResult,
    RetakeComparisonLLMOutput,
    RubricGradingResult,
    SynthesisResult,
    TranscriptAnnotationsResult,
)
from app.services.gemini_client import MODEL_HYDROGEN


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


@asynccontextmanager
async def _app_clients():
    email_a = f"phase5-retake-a-{uuid.uuid4().hex[:10]}@example.com"
    email_b = f"phase5-retake-b-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user_a = User(
            email=email_a,
            password_hash=hash_password("testpassword123"),
            display_name="Retake Tester A",
            is_demo=False,
        )
        user_b = User(
            email=email_b,
            password_hash=hash_password("testpassword123"),
            display_name="Retake Tester B",
            is_demo=False,
        )
        db.add_all([user_a, user_b])
        await db.commit()
        await db.refresh(user_a)
        await db.refresh(user_b)
        uid_a, uid_b = user_a.id, user_b.id

    tok_a = create_access_token(uid_a)
    tok_b = create_access_token(uid_b)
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
            headers={"Authorization": f"Bearer {tok_a}"},
        ) as client_a:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {tok_b}"},
            ) as client_b:
                yield client_a, client_b, uid_a, uid_b, created_session_ids, checkpointer
    finally:
        for sid in created_session_ids:
            await checkpointer.adelete_thread(f"session:{sid}")
            storage_provider.delete_session_dir(sid)
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id.in_([uid_a, uid_b])))
            await db.commit()
        await pool.close()


async def _seed_parent_session(
    user_id: uuid.UUID,
    *,
    status: str = "completed",
    retake_type: str | None = None,
    attempted_core: int = 2,
    question_count: int = 3,
    with_report: bool = True,
    overall_score: int | None = 74,
    created_at: datetime | None = None,
) -> uuid.UUID:
    plan = [
        {
            "index": i,
            "question": f"Core question {i + 1} about distributed systems?",
            "competency": "Architectural Depth",
            "target_depth": 4,
        }
        for i in range(question_count)
    ]
    async with async_session_maker() as db:
        sess = InterviewSession(
            user_id=user_id,
            retake_type=retake_type,
            preset_id="system-design",
            target_role="Systems Architect",
            title="Systems Architect — Technical",
            status=status,
            modality="text",
            eval_mode="exam",
            round_type="technical",
            persona="bar_raiser",
            company_style="faang_lp",
            candidate_level="mid",
            target_level="senior",
            adaptive_difficulty=True,
            length_preset="sprint_10m" if retake_type != "micro_drill" else None,
            warmup_enabled=False,
            topic="Distributed Caching",
            context_brief={
                "custom_vocab": ["Redis", "ConsistentHashing"],
                "selected_question_indices": [0] if retake_type == "micro_drill" else None,
            },
            question_plan=plan,
            attempted_core_questions=attempted_core,
            overall_score=overall_score if with_report else None,
            letter_grade="B" if with_report else None,
            created_at=created_at or datetime.now(UTC),
            completed_at=datetime.now(UTC) if status in ("completed", "partial") else None,
        )
        db.add(sess)
        await db.flush()

        for q_idx in range(attempted_core):
            db.add(
                SessionTurn(
                    session_id=sess.id,
                    turn_index=q_idx * 2,
                    phase="core",
                    question_index=q_idx,
                    speaker="interviewer",
                    action_type="question",
                    transcript=plan[q_idx]["question"],
                )
            )
            db.add(
                SessionTurn(
                    session_id=sess.id,
                    turn_index=q_idx * 2 + 1,
                    phase="core",
                    question_index=q_idx,
                    speaker="candidate",
                    action_type="answer",
                    transcript=f"My detailed answer for question {q_idx + 1} with 99ms latency.",
                )
            )

        if with_report:
            db.add(
                SessionReport(
                    session_id=sess.id,
                    rubric_scores=[
                        {"pillar": "Technical Accuracy", "score": 7.5, "rationale": "Solid."},
                        {"pillar": "Architectural Depth", "score": 7.0, "rationale": "Good."},
                        {"pillar": "Trade-off Analysis", "score": 7.5, "rationale": "Fair."},
                        {"pillar": "Edge Cases & Reliability", "score": 7.0, "rationale": "Ok."},
                        {"pillar": "Communication Clarity", "score": 8.0, "rationale": "Clear."},
                    ],
                    question_evaluations=[
                        {
                            "question_index": q_idx,
                            "question_text": plan[q_idx]["question"],
                            "score": 6.5 if q_idx == 1 else 8.0,
                            "evidence_quote": f"My detailed answer for question {q_idx + 1}",
                            "whats_good": "Direct framing.",
                            "whats_missing": f"Missing failover metrics on Q{q_idx + 1}.",
                            "how_to_improve": "Quantify shard rebalance latency.",
                            "confidence": "high",
                            "confidence_reason": "Clear core explanation.",
                            "timed_out": False,
                            "timeout_diagnosis": None,
                            "own_voice_rewrite": "Tightened answer.",
                        }
                        for q_idx in range(attempted_core)
                    ],
                    annotated_transcript=[],
                    red_flags=[],
                    areas_of_improvement=[
                        {
                            "area": "Failover Metrics",
                            "priority": "high",
                            "actionable_tip": "Quote p99 failover targets.",
                        }
                    ],
                )
            )

        await db.commit()
        return sess.id


@pytest.mark.asyncio
async def test_retake_guards_and_inheritance_rules() -> None:
    async with _app_clients() as (client_a, client_b, uid_a, _uid_b, created_ids, _ckpt):
        # 1. Eligible partial parent (2 of 3 questions attempted, report present)
        partial_parent = await _seed_parent_session(
            uid_a, status="partial", attempted_core=2, question_count=3, with_report=True
        )
        created_ids.append(str(partial_parent))

        # 2. Ineligible parents: 0-attempted partial without report, and in_progress
        zero_partial = await _seed_parent_session(
            uid_a, status="partial", attempted_core=0, question_count=3, with_report=False
        )
        in_progress = await _seed_parent_session(
            uid_a, status="in_progress", attempted_core=1, question_count=3, with_report=False
        )
        created_ids.extend([str(zero_partial), str(in_progress)])

        # Ownership enforced
        forbidden = await client_b.post(
            f"/api/sessions/{partial_parent}/retake", json={"retake_type": "polish"}
        )
        assert forbidden.status_code == 404

        # Unreportable parents rejected 422
        assert (
            await client_a.post(
                f"/api/sessions/{zero_partial}/retake", json={"retake_type": "polish"}
            )
        ).status_code == 422
        assert (
            await client_a.post(
                f"/api/sessions/{in_progress}/retake", json={"retake_type": "transfer"}
            )
        ).status_code == 422

        # Micro-drill invalid index guards (index 2 was NOT attempted on partial parent)
        for bad_indices in (None, [], [2], [-1], [0, 0], [0, 1, 2]):
            bad_resp = await client_a.post(
                f"/api/sessions/{partial_parent}/retake",
                json={"retake_type": "micro_drill", "question_indices": bad_indices},
            )
            assert bad_resp.status_code == 422, f"Expected 422 for {bad_indices}"

        # Polish inherits length/warmup, forces adaptive_difficulty=False, strips selected indices
        polish_resp = await client_a.post(
            f"/api/sessions/{partial_parent}/retake", json={"retake_type": "polish"}
        )
        assert polish_resp.status_code == 201
        polish_id = polish_resp.json()["session_id"]
        created_ids.append(polish_id)
        polish_detail = (await client_a.get(f"/api/sessions/{polish_id}")).json()
        assert polish_detail["parent_session_id"] == str(partial_parent)
        assert polish_detail["retake_type"] == "polish"
        assert polish_detail["adaptive_difficulty"] is False
        assert polish_detail["length_preset"] == "sprint_10m"
        assert polish_detail["warmup_enabled"] is False
        assert "selected_question_indices" not in (polish_detail["context_brief"] or {})

        # Transfer preserves adaptive_difficulty=True
        transfer_resp = await client_a.post(
            f"/api/sessions/{partial_parent}/retake", json={"retake_type": "transfer"}
        )
        assert transfer_resp.status_code == 201
        transfer_id = transfer_resp.json()["session_id"]
        created_ids.append(transfer_id)
        transfer_detail = (await client_a.get(f"/api/sessions/{transfer_id}")).json()
        assert transfer_detail["adaptive_difficulty"] is True
        assert transfer_detail["retake_type"] == "transfer"

        # Valid micro_drill sets length_preset=None, warmup_enabled=False, adaptive=False
        drill_resp = await client_a.post(
            f"/api/sessions/{partial_parent}/retake",
            json={"retake_type": "micro_drill", "question_indices": [1]},
        )
        assert drill_resp.status_code == 201
        drill_id = drill_resp.json()["session_id"]
        created_ids.append(drill_id)
        drill_detail = (await client_a.get(f"/api/sessions/{drill_id}")).json()
        assert drill_detail["length_preset"] is None
        assert drill_detail["warmup_enabled"] is False
        assert drill_detail["adaptive_difficulty"] is False
        assert drill_detail["context_brief"]["selected_question_indices"] == [1]

        # Prior micro_drill parent rejects polish/transfer (422), allows "Drill Again" (201)
        prior_drill = await _seed_parent_session(
            uid_a,
            status="completed",
            retake_type="micro_drill",
            attempted_core=1,
            question_count=1,
            with_report=True,
        )
        created_ids.append(str(prior_drill))
        assert (
            await client_a.post(
                f"/api/sessions/{prior_drill}/retake", json={"retake_type": "polish"}
            )
        ).status_code == 422
        assert (
            await client_a.post(
                f"/api/sessions/{prior_drill}/retake", json={"retake_type": "transfer"}
            )
        ).status_code == 422
        drill_again = await client_a.post(
            f"/api/sessions/{prior_drill}/retake",
            json={"retake_type": "micro_drill", "question_indices": [0]},
        )
        assert drill_again.status_code == 201
        created_ids.append(drill_again.json()["session_id"])


@pytest.mark.asyncio
async def test_retake_start_plan_session_and_retake_comparison_eval() -> None:
    async with _app_clients() as (client_a, _client_b, uid_a, _uid_b, created_ids, _ckpt):
        # Partial parent with 3 planned questions but only 2 attempted
        parent_id = await _seed_parent_session(
            uid_a, status="partial", attempted_core=2, question_count=3, with_report=True
        )
        created_ids.append(str(parent_id))

        # 1. Polish start copies only parent_plan[:2] without calling plan LLM
        polish_id = (
            await client_a.post(f"/api/sessions/{parent_id}/retake", json={"retake_type": "polish"})
        ).json()["session_id"]
        created_ids.append(polish_id)

        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(),
        ) as mock_live_llm:
            start_polish = await client_a.post(f"/api/sessions/{polish_id}/start")
            assert start_polish.status_code == 200
            assert mock_live_llm.await_count == 0

        polish_detail = (await client_a.get(f"/api/sessions/{polish_id}")).json()
        assert len(polish_detail["question_plan"]) == 2
        assert polish_detail["question_plan"][0]["question"].startswith("Core question 1")
        assert polish_detail["question_plan"][1]["question"].startswith("Core question 2")

        # 2. Transfer start sends parent questions as exclusion list
        transfer_id = (
            await client_a.post(
                f"/api/sessions/{parent_id}/retake", json={"retake_type": "transfer"}
            )
        ).json()["session_id"]
        created_ids.append(transfer_id)

        mock_transfer_plan = SessionPlanOutput(
            questions=[
                PlannedQuestion(
                    question="Design a multi-region event bus.",
                    competency="Architectural Depth",
                    target_depth=4,
                ),
                PlannedQuestion(
                    question="How do you mitigate clock skew in distributed locks?",
                    competency="Edge Cases & Reliability",
                    target_depth=4,
                ),
                PlannedQuestion(
                    question="Explain backpressure in streaming ingestion.",
                    competency="Trade-off Analysis",
                    target_depth=4,
                ),
            ]
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(return_value=mock_transfer_plan),
        ) as mock_transfer_llm:
            start_transfer = await client_a.post(f"/api/sessions/{transfer_id}/start")
            assert start_transfer.status_code == 200
            assert mock_transfer_llm.await_count == 1
            sent_human = mock_transfer_llm.await_args.args[1][1].content
            assert "Core question 1 about distributed systems?" in sent_human

        # 3. Micro-drill start loads selected question [1] + prior whats_missing notes
        drill_id = (
            await client_a.post(
                f"/api/sessions/{parent_id}/retake",
                json={"retake_type": "micro_drill", "question_indices": [1]},
            )
        ).json()["session_id"]
        created_ids.append(drill_id)

        start_drill = await client_a.post(f"/api/sessions/{drill_id}/start")
        assert start_drill.status_code == 200
        drill_detail = (await client_a.get(f"/api/sessions/{drill_id}")).json()
        assert len(drill_detail["question_plan"]) == 1
        assert drill_detail["question_plan"][0]["question"].startswith("Core question 2")

        # Answer the micro-drill question and run post_interview_graph to verify RetakeComparison
        mock_turn_decision = TurnDecision(
            turn_classification="answer",
            clarification_quality="none",
            should_probe=False,
            difficulty_delta=0,
            interviewer_reply="That wraps up our core questions. What questions do you have?",
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(return_value=mock_turn_decision),
        ) as mock_eval_turn:
            turn_resp = await client_a.post(
                f"/api/sessions/{drill_id}/turn",
                data={
                    "action_type": "answer",
                    "text": (
                        "We bounded p99 shard rebalance latency under 180ms "
                        "using pre-warmed replicas."
                    ),
                },
            )
            assert turn_resp.status_code == 200
            assert "Missing failover metrics on Q2." in mock_eval_turn.await_args.args[1][1].content

        # Mark drill evaluating and run post_interview_evaluation directly with mocked Hydrogen
        async with async_session_maker() as db:
            drill_row = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == uuid.UUID(drill_id))
                )
            ).scalar_one()
            drill_row.status = "evaluating"
            await db.commit()

        hydrogen_models_seen: list[tuple[str, str | None]] = []

        async def _mock_post_llm(
            model_name, _messages, *, structured_schema=None, thinking_level=None, **_kw
        ):
            if structured_schema is RubricGradingResult:
                return RubricGradingResult(
                    rubric_scores=[
                        PillarScore(pillar="Technical Accuracy", score=8.5, rationale="Strong."),
                        PillarScore(pillar="Architectural Depth", score=8.5, rationale="Deep."),
                        PillarScore(pillar="Trade-off Analysis", score=8.5, rationale="Balanced."),
                        PillarScore(
                            pillar="Edge Cases & Reliability", score=8.5, rationale="Quantified."
                        ),
                        PillarScore(
                            pillar="Communication Clarity", score=8.5, rationale="Crisp."
                        ),
                    ],
                    question_grades=[
                        QuestionGradeOutput(
                            question_index=0,
                            question_text="Core question 2 about distributed systems?",
                            score=8.5,
                            evidence_quote="bounded p99 shard rebalance latency under 180ms",
                            whats_good="Quantified failover latency.",
                            whats_missing="Mentioned replica lag budget briefly.",
                            how_to_improve="Discuss quorum loss edge cases.",
                            confidence="high",
                            confidence_reason="Concrete metrics provided.",
                        )
                    ],
                )
            if structured_schema is OwnVoiceRewritesResult:
                return OwnVoiceRewritesResult(
                    rewrites=[OwnVoiceRewriteItem(question_index=0, own_voice_rewrite="Clean.")]
                )
            if structured_schema is TranscriptAnnotationsResult:
                return TranscriptAnnotationsResult(segments=[])
            if structured_schema is RedFlagsResult:
                return RedFlagsResult(red_flags=[])
            if structured_schema is RetakeComparisonLLMOutput:
                hydrogen_models_seen.append((model_name, thinking_level))
                return RetakeComparisonLLMOutput(
                    improvements_verified=["Closed failover metric gap with 180ms p99 SLA."],
                    remaining_gaps=["Quorum split-brain recovery details."],
                    verdict="Clear improvement over the initial attempt.",
                )
            if structured_schema is SynthesisResult:
                return SynthesisResult(
                    areas_of_improvement=[
                        AreaOfImprovement(
                            area="Quorum Recovery",
                            priority="low",
                            actionable_tip="Detail Raft leader lease timeouts.",
                        )
                    ],
                    new_checklist_items=[
                        ChecklistSuggestion(topic="Quorum", action_item="Review Raft leases.")
                    ],
                )
            raise AssertionError(f"Unexpected schema {structured_schema}")

        with patch(
            "app.graphs.post_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(side_effect=_mock_post_llm),
        ):
            await run_post_interview_evaluation(uuid.UUID(drill_id), ended_early=False)

        assert hydrogen_models_seen == [(MODEL_HYDROGEN, "high")]
        finished_drill = (await client_a.get(f"/api/sessions/{drill_id}")).json()
        assert finished_drill["status"] == "completed"
        assert finished_drill["overall_score"] == 85
        comp = finished_drill["report"]["retake_comparison"]
        assert comp["parent_session_id"] == str(parent_id)
        assert comp["retake_type"] == "micro_drill"
        assert comp["score_delta"] == 85 - 74
        assert comp["pillar_deltas"]["Architectural Depth"] == 1.5
        assert comp["improvements_verified"] == ["Closed failover metric gap with 180ms p99 SLA."]


@pytest.mark.asyncio
async def test_archive_filters_and_full_cascade_delete() -> None:
    async with _app_clients() as (client_a, client_b, uid_a, _uid_b, created_ids, checkpointer):
        older_date = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)
        newer_date = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)

        s_old = await _seed_parent_session(
            uid_a, status="completed", attempted_core=1, created_at=older_date
        )
        s_new = await _seed_parent_session(
            uid_a, status="partial", attempted_core=1, created_at=newer_date
        )
        created_ids.extend([str(s_old), str(s_new)])

        # Archive filters: role, round_type, eval_mode, status, date range
        filtered = await client_a.get(
            "/api/sessions",
            params={
                "role": "systems architect",
                "round_type": "technical",
                "eval_mode": "exam",
                "status": "partial",
                "date_from": "2026-12-01",
                "date_to": "2026-12-31",
            },
        )
        assert filtered.status_code == 200
        data = filtered.json()
        assert data["total"] == 1
        assert data["items"][0]["id"] == str(s_new)

        # Create live checkpoint + disk audio file for s_old, then verify DELETE cascade
        start_resp = await client_a.post(
            "/api/sessions",
            json={
                "modality": "text",
                "eval_mode": "coach",
                "round_type": "technical",
                "persona": "friendly_peer",
                "company_style": "none",
                "candidate_level": "mid",
                "target_level": "mid",
                "length_preset": "sprint_10m",
                "warmup_enabled": False,
                "topic": "Postgres",
            },
        )
        del_id = start_resp.json()["session_id"]
        created_ids.append(del_id)

        mock_plan = SessionPlanOutput(
            questions=[
                PlannedQuestion(
                    question="Explain MVCC in Postgres.",
                    competency="Technical Accuracy",
                    target_depth=3,
                )
            ]
        )
        with patch(
            "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
            new=AsyncMock(return_value=mock_plan),
        ):
            assert (await client_a.post(f"/api/sessions/{del_id}/start")).status_code == 200

        # Confirm checkpoint exists and create a session audio file on disk
        thread_cfg = {"configurable": {"thread_id": f"session:{del_id}"}}
        assert await checkpointer.aget_tuple(thread_cfg) is not None

        audio_file = storage_provider.resolve_path(f"sessions/{del_id}/turn_1.webm")
        audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio_file.write_bytes(b"fake-webm-bytes")
        assert audio_file.exists()

        # Other user cannot delete
        assert (await client_b.delete(f"/api/sessions/{del_id}")).status_code == 404

        # Owner deletes -> 204, DB + disk + LangGraph checkpoint thread all cleaned up
        del_resp = await client_a.delete(f"/api/sessions/{del_id}")
        assert del_resp.status_code == 204

        assert (await client_a.get(f"/api/sessions/{del_id}")).status_code == 404
        assert not audio_file.parent.exists()
        assert await checkpointer.aget_tuple(thread_cfg) is None

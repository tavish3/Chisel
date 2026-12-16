import asyncio
import uuid
from unittest.mock import patch

import pytest
from langchain_google_genai.chat_models import GoogleRateLimitError
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.core.sse import evaluation_bus
from app.db.models import (
    InterviewSession,
    SessionReport,
    SessionTurn,
    StudyChecklistItem,
    User,
)
from app.db.session import async_session_maker, engine
from app.graphs.post_interview.graph import post_interview_graph, run_post_interview_evaluation
from app.graphs.post_interview.nodes import (
    compute_letter_grade,
    compute_overall_score,
    snap_evidence_quote,
)
from app.schemas.report import (
    AreaOfImprovement,
    ChecklistSuggestion,
    ClosingQuestionsGrade,
    OwnVoiceRewriteItem,
    OwnVoiceRewritesResult,
    PillarScore,
    QuestionGradeOutput,
    RedFlagItem,
    RedFlagsResult,
    RubricGradingResult,
    SynthesisResult,
    TranscriptAnnotationItem,
    TranscriptAnnotationsResult,
)
from app.services.gemini_client import MODEL_FLASH, MODEL_HYDROGEN


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


def test_score_and_letter_grade_math() -> None:
    pillars = [
        PillarScore(pillar="Technical Accuracy", score=8.5, rationale="Solid."),
        PillarScore(pillar="Architectural Depth", score=8.0, rationale="Good."),
        PillarScore(pillar="Trade-off Analysis", score=9.0, rationale="Clear."),
        PillarScore(pillar="Edge Cases & Reliability", score=8.0, rationale="Covered."),
        PillarScore(pillar="Communication Clarity", score=8.5, rationale="Crisp."),
    ]
    # (8.5 + 8.0 + 9.0 + 8.0 + 8.5) / 50 * 100 = 42 / 50 * 100 = 84
    score = compute_overall_score(pillars)
    assert score == 84
    assert compute_letter_grade(score) == "A-"

    expected_scale = [
        (100, "A+"),
        (93, "A+"),
        (92, "A"),
        (88, "A"),
        (87, "A-"),
        (83, "A-"),
        (82, "B+"),
        (78, "B+"),
        (77, "B"),
        (73, "B"),
        (72, "B-"),
        (68, "B-"),
        (67, "C+"),
        (63, "C+"),
        (62, "C"),
        (58, "C"),
        (57, "D"),
        (50, "D"),
        (49, "F"),
        (0, "F"),
    ]
    for numeric, letter in expected_scale:
        assert compute_letter_grade(numeric) == letter


def test_snap_evidence_quote_fuzzy_and_core_isolation() -> None:
    core_q0_texts = [
        "In our billing service, we cut p99 latency from 420ms down to 85ms "
        "using Redis read-through caching and Postgres partial indexes."
    ]

    exact = "cut p99 latency from 420ms down to 85ms"
    assert snap_evidence_quote(exact, core_q0_texts) == exact

    slightly_paraphrased = "cut p99 latency from 420ms to 85ms with Redis read-through caching"
    snapped = snap_evidence_quote(slightly_paraphrased, core_q0_texts)
    assert snapped in core_q0_texts[0]
    assert "Redis read-through caching" in snapped

    # Unrelated quote still falls back to a genuine verbatim excerpt from core_q0_texts
    hallucinated = "deployed kubernetes operators across twelve availability zones"
    fallback = snap_evidence_quote(hallucinated, core_q0_texts)
    assert fallback in core_q0_texts[0]
    assert len(fallback) > 0


@pytest.mark.asyncio
async def test_post_interview_graph_semaphore_fuzzy_snap_timeout_and_checklist_dedup() -> None:
    email = f"phase3-graph-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user = User(
            email=email,
            password_hash=hash_password("testpassword123"),
            display_name="Phase 3 Tester",
            is_demo=False,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        user_id = user.id

        # Seed an existing checklist item to verify deduplication
        existing_item = StudyChecklistItem(
            user_id=user_id,
            target_role="Backend Engineer",
            topic="Cache Invalidation",
            action_item="Practice explaining write-through vs TTL invalidation trade-offs.",
            is_completed=False,
        )
        db.add(existing_item)

        sess = InterviewSession(
            user_id=user_id,
            target_role="Backend Engineer",
            title="Backend Engineer — Technical",
            status="evaluating",
            modality="text",
            eval_mode="exam",
            round_type="technical",
            persona="skeptical_hiring_manager",
            company_style="none",
            candidate_level="mid",
            target_level="senior",
            adaptive_difficulty=True,
            length_preset="sprint_10m",
            warmup_enabled=True,
            question_plan=[
                {
                    "index": 0,
                    "question": "Design a low-latency cache layer.",
                    "competency": "Architectural Depth",
                    "target_depth": 4,
                },
                {
                    "index": 1,
                    "question": "How do you prevent database deadlocks under spike load?",
                    "competency": "Edge Cases & Reliability",
                    "target_depth": 4,
                },
            ],
            attempted_core_questions=2,
        )
        db.add(sess)
        await db.flush()
        session_id = sess.id

        turns = [
            # Warmup turn (timed_out=True and tempting phrase MUST NOT leak into core Q0!)
            SessionTurn(
                session_id=session_id,
                turn_index=0,
                phase="warmup",
                question_index=-1,
                speaker="interviewer",
                action_type="question",
                transcript="Tell me about yourself.",
            ),
            SessionTurn(
                session_id=session_id,
                turn_index=1,
                phase="warmup",
                question_index=-1,
                speaker="candidate",
                action_type="answer",
                transcript="WARMUP_ONLY_QUOTE I built small hobby scripts.",
                timed_out=True,
            ),
            # Core Q0: smart clarification + normal answer (timed_out=False)
            SessionTurn(
                session_id=session_id,
                turn_index=2,
                phase="core",
                question_index=0,
                speaker="interviewer",
                action_type="question",
                transcript="Design a low-latency cache layer.",
            ),
            SessionTurn(
                session_id=session_id,
                turn_index=3,
                phase="core",
                question_index=0,
                speaker="candidate",
                action_type="clarify",
                transcript="What read-to-write ratio and stale-read tolerance should we assume?",
                clarification_quality="smart",
            ),
            SessionTurn(
                session_id=session_id,
                turn_index=4,
                phase="core",
                question_index=0,
                speaker="interviewer",
                action_type="clarify",
                transcript="Assume 95% reads and up to 5 seconds stale tolerance.",
            ),
            SessionTurn(
                session_id=session_id,
                turn_index=5,
                phase="core",
                question_index=0,
                speaker="candidate",
                action_type="answer",
                transcript=(
                    "For our checkout service I deployed Redis Cluster with singleflight "
                    "coalescing and reduced database CPU from 82% down to 24%."
                ),
                timed_out=False,
            ),
            # Core Q1: timed_out=True answer
            SessionTurn(
                session_id=session_id,
                turn_index=6,
                phase="core",
                question_index=1,
                speaker="interviewer",
                action_type="question",
                transcript="How do you prevent database deadlocks under spike load?",
            ),
            SessionTurn(
                session_id=session_id,
                turn_index=7,
                phase="core",
                question_index=1,
                speaker="candidate",
                action_type="answer",
                transcript=(
                    "We enforce consistent lock ordering across rows "
                    "and retry transient 40P01 errors."
                ),
                timed_out=True,
            ),
            # Closing phase
            SessionTurn(
                session_id=session_id,
                turn_index=8,
                phase="closing",
                question_index=-1,
                speaker="interviewer",
                action_type="question",
                transcript="What questions do you have for us?",
            ),
            SessionTurn(
                session_id=session_id,
                turn_index=9,
                phase="closing",
                question_index=-1,
                speaker="candidate",
                action_type="answer",
                transcript="How does your team run post-incident reviews?",
            ),
        ]
        db.add_all(turns)
        await db.commit()

    try:
        active_hydrogen_calls = 0
        max_concurrent_hydrogen_calls = 0
        observed_schemas: list[str] = []

        from app.services.gemini_client import get_gemini_semaphore

        async def fake_ainvoke(
            model_name: str,
            _messages,
            *,
            structured_schema=None,
            thinking_level=None,
            use_semaphore=False,
        ):
            nonlocal active_hydrogen_calls, max_concurrent_hydrogen_calls
            schema_name = structured_schema.__name__ if structured_schema else "text"
            observed_schemas.append(f"{model_name}:{schema_name}:{thinking_level}")

            async def _run_body():
                nonlocal active_hydrogen_calls, max_concurrent_hydrogen_calls
                if model_name == MODEL_HYDROGEN:
                    active_hydrogen_calls += 1
                    max_concurrent_hydrogen_calls = max(
                        max_concurrent_hydrogen_calls, active_hydrogen_calls
                    )
                    await asyncio.sleep(0.05)
                    active_hydrogen_calls -= 1

                if structured_schema is RubricGradingResult:
                    return RubricGradingResult(
                        rubric_scores=[
                            PillarScore(
                                pillar="Technical Accuracy", score=9.0, rationale="Accurate."
                            ),
                            PillarScore(
                                pillar="Architectural Depth", score=8.5, rationale="Strong."
                            ),
                            PillarScore(
                                pillar="Trade-off Analysis", score=8.5, rationale="Smart scoping."
                            ),
                            PillarScore(
                                pillar="Edge Cases & Reliability", score=8.0, rationale="Handled."
                            ),
                            PillarScore(
                                pillar="Communication Clarity", score=8.0, rationale="Clear."
                            ),
                        ],
                        question_grades=[
                            QuestionGradeOutput(
                                question_index=0,
                                question_text="Design a low-latency cache layer.",
                                score=9.0,
                                # Slightly paraphrased to verify fuzzy-snap + core isolation
                                evidence_quote=(
                                    "deployed Redis Cluster with singleflight "
                                    "and reduced DB CPU from 82% to 24%"
                                ),
                                whats_good=(
                                    "Smart clarifying question on stale-read tolerance "
                                    "and singleflight."
                                ),
                                whats_missing="Mention hot-key replication.",
                                how_to_improve="Add shard-key salting strategy.",
                                confidence="high",
                                confidence_reason="Specific architecture and metrics.",
                                timed_out=False,
                                timeout_diagnosis="Should be cleared because Q0 did not time out",
                            ),
                            QuestionGradeOutput(
                                question_index=1,
                                question_text=(
                                    "How do you prevent database deadlocks under spike load?"
                                ),
                                score=7.5,
                                # Intentionally tries to quote warmup -> MUST snap to Q1 core!
                                evidence_quote="WARMUP_ONLY_QUOTE I built small hobby scripts",
                                whats_good="Identified consistent lock ordering.",
                                whats_missing="Did not finish jittered backoff explanation.",
                                how_to_improve="Lead with deadlock prevention pattern first.",
                                confidence="medium",
                                confidence_reason="Timed out before full completion.",
                                # Deliberately wrong; node must enforce True from core turn!
                                timed_out=False,
                                timeout_diagnosis="Answer cut off while outlining retry backoff.",
                            ),
                        ],
                        closing_questions_grade=ClosingQuestionsGrade(
                            score=8.5, feedback="Thoughtful engineering culture question."
                        ),
                    )
                if structured_schema is OwnVoiceRewritesResult:
                    return OwnVoiceRewritesResult(
                        rewrites=[
                            OwnVoiceRewriteItem(
                                question_index=0,
                                own_voice_rewrite=(
                                    "In our checkout service, after clarifying 95% read ratio, "
                                    "I deployed Redis Cluster with singleflight..."
                                ),
                            ),
                            OwnVoiceRewriteItem(
                                question_index=1,
                                own_voice_rewrite=(
                                    "To prevent deadlocks under spike load, we enforced "
                                    "canonical row lock ordering and bounded 40P01 retries..."
                                ),
                            ),
                        ]
                    )
                if structured_schema is TranscriptAnnotationsResult:
                    return TranscriptAnnotationsResult(
                        segments=[
                            TranscriptAnnotationItem(
                                turn_index=5,
                                text="reduced database CPU from 82% down to 24%",
                                label="strong",
                                tooltip_note="Concrete before/after infrastructure metric.",
                            ),
                            TranscriptAnnotationItem(
                                turn_index=7,
                                text="retry transient 40P01 errors",
                                label="vague",
                                tooltip_note="Specify bounded exponential backoff with jitter.",
                            ),
                        ]
                    )
                if structured_schema is RedFlagsResult:
                    return RedFlagsResult(
                        red_flags=[
                            RedFlagItem(
                                category="missing_metrics",
                                severity="warning",
                                evidence_quote="retry transient 40P01 errors",
                                explanation="No deadlock rate or retry ceiling quantified on Q1.",
                            )
                        ]
                    )
                if structured_schema is SynthesisResult:
                    return SynthesisResult(
                        areas_of_improvement=[
                            AreaOfImprovement(
                                area="Bounded Retry Jitter",
                                priority="high",
                                actionable_tip=(
                                    "Always specify max attempts and jitter on 40P01 retries."
                                ),
                            )
                        ],
                        new_checklist_items=[
                            # Exact duplicate of seeded item -> must be deduplicated!
                            ChecklistSuggestion(
                                topic="cache invalidation",
                                action_item=(
                                    "Practice explaining write-through vs TTL "
                                    "invalidation trade-offs."
                                ),
                            ),
                            # Genuinely new item -> must be inserted!
                            ChecklistSuggestion(
                                topic="Deadlock Backoff",
                                action_item=(
                                    "Quantify max retry bounds and jitter for PostgreSQL 40P01."
                                ),
                            ),
                        ],
                    )
                raise AssertionError(f"Unexpected schema {structured_schema}")

            if use_semaphore:
                async with get_gemini_semaphore():
                    return await _run_body()
            return await _run_body()

        evaluation_bus.reset_session(session_id)
        history_before, queue = evaluation_bus.subscribe(session_id)
        assert history_before == []

        with patch(
            "app.graphs.post_interview.nodes.ainvoke_with_retry_and_fallback",
            side_effect=fake_ainvoke,
        ):
            await run_post_interview_evaluation(session_id, ended_early=False)

        evaluation_bus.unsubscribe(session_id, queue)

        # Verify Semaphore(2) capped parallel specialists to <= 2 concurrently
        assert max_concurrent_hydrogen_calls == 2
        assert any(
            s.startswith(f"{MODEL_HYDROGEN}:RubricGradingResult:high") for s in observed_schemas
        )

        # Drain queued SSE events and confirm complete arrived
        drained: list[tuple[str, dict]] = []
        while not queue.empty():
            drained.append(queue.get_nowait())
        event_names = [name for name, _ in drained]
        assert "progress" in event_names
        assert event_names[-1] == "complete"
        assert drained[-1][1]["overall_score"] == 84
        assert drained[-1][1]["letter_grade"] == "A-"

        # Inspect persisted DB state
        async with async_session_maker() as db:
            db_sess = (
                await db.execute(select(InterviewSession).where(InterviewSession.id == session_id))
            ).scalar_one()
            assert db_sess.status == "completed"
            assert db_sess.overall_score == 84
            assert db_sess.letter_grade == "A-"
            assert db_sess.completed_at is not None

            report = (
                await db.execute(
                    select(SessionReport).where(SessionReport.session_id == session_id)
                )
            ).scalar_one()
            assert len(report.rubric_scores) == 5
            assert len(report.question_evaluations) == 2

            q0_eval, q1_eval = report.question_evaluations
            # Q0 quote snapped verbatim into Q0's core turn 5 and timed_out cleared
            assert q0_eval["evidence_quote"] in (
                "For our checkout service I deployed Redis Cluster with singleflight coalescing "
                "and reduced database CPU from 82% down to 24%."
            )
            assert "Redis Cluster" in q0_eval["evidence_quote"]
            assert q0_eval["timed_out"] is False
            assert q0_eval["timeout_diagnosis"] is None
            assert "checkout service" in q0_eval["own_voice_rewrite"]

            # Q1 quote NEVER snapped to warmup; snapped into Q1 core turn 7, timed_out=True
            assert "WARMUP_ONLY_QUOTE" not in q1_eval["evidence_quote"]
            assert q1_eval["evidence_quote"] in (
                "We enforce consistent lock ordering across rows and retry transient 40P01 errors."
            )
            assert q1_eval["timed_out"] is True
            assert "retry backoff" in q1_eval["timeout_diagnosis"]
            assert report.closing_questions_grade["score"] == 8.5

            # Checklist deduplication: 1 pre-seeded + 1 new = 2 total (NOT 3)
            checklist_rows = (
                (
                    await db.execute(
                        select(StudyChecklistItem).where(StudyChecklistItem.user_id == user_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(checklist_rows) == 2
            assert any(item.topic == "Deadlock Backoff" for item in checklist_rows)
    finally:
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()


@pytest.mark.asyncio
async def test_hydrogen_429_fallback_to_flash_in_post_interview() -> None:
    """Verify gemini-4-hydrogen falls back to gemini-3.8-flash on exhausted 429 retries."""
    from app.services.gemini_client import ainvoke_with_retry_and_fallback

    models_called: list[tuple[str, str | None]] = []

    class FakeRunnable:
        def __init__(self, model_name: str, thinking_level: str | None) -> None:
            self.model_name = model_name
            self.thinking_level = thinking_level

        async def ainvoke(self, _messages):
            models_called.append((self.model_name, self.thinking_level))
            if self.model_name == MODEL_HYDROGEN:
                raise GoogleRateLimitError("429 RESOURCE_EXHAUSTED")
            return RedFlagsResult(red_flags=[])

    class FakeModel:
        def __init__(self, model_name: str, thinking_level: str | None = None) -> None:
            self.model_name = model_name
            self.thinking_level = thinking_level

        def with_structured_output(self, _schema, method="json_schema"):
            assert method == "json_schema"
            return FakeRunnable(self.model_name, self.thinking_level)

    async def no_sleep(_delay: float) -> None:
        return None

    with (
        patch(
            "app.services.gemini_client.get_chat_model",
            side_effect=lambda m, thinking_level=None: FakeModel(m, thinking_level),
        ),
        patch("app.services.gemini_client.asyncio.sleep", side_effect=no_sleep),
    ):
        res = await ainvoke_with_retry_and_fallback(
            MODEL_HYDROGEN,
            ["test"],
            structured_schema=RedFlagsResult,
            thinking_level="high",
            use_semaphore=True,
        )

    assert isinstance(res, RedFlagsResult)
    assert models_called == [
        (MODEL_HYDROGEN, "high"),
        (MODEL_HYDROGEN, "high"),
        (MODEL_HYDROGEN, "high"),
        (MODEL_HYDROGEN, "high"),
        (MODEL_FLASH, None),
    ]
    # Keep unused import referenced cleanly
    assert post_interview_graph is not None

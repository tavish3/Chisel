import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from langchain_google_genai.chat_models import GoogleRateLimitError
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete, func, select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.storage import _probe_media_info, storage_provider
from app.db.models import (
    InterviewSession,
    SessionReport,
    SessionTurn,
    StoryBankEntry,
    StudyChecklistItem,
    User,
)
from app.db.seed_demo import (
    DEMO_EMAIL,
    DEMO_PASSWORD,
    SESSION_ID_BEHAVIORAL_EXAM,
    SESSION_ID_CASE_COACH,
    SESSION_ID_TECH_VOICE_PARENT,
    SESSION_ID_TECH_VOICE_POLISH,
    seed_demo_data,
)
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.graphs.live_interview.state import PlannedQuestion, SessionPlanOutput, TurnDecision
from app.graphs.post_interview.graph import run_post_interview_evaluation
from app.main import app
from app.schemas.report import RedFlagsResult
from app.services.gemini_client import (
    MODEL_FLASH_LITE,
    ainvoke_with_retry,
)
from app.services.stt_service import MODEL_TRANSCRIBE, transcribe_live
from app.services.tts_service import (
    DEFAULT_RIME_TTS_URL,
    TTSSynthesisError,
    synthesize_speech,
)


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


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


@asynccontextmanager
async def _live_client_with_checkpointer():
    email = f"phase6-resilience-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user = User(
            email=email,
            password_hash=hash_password("testpassword123"),
            display_name="Phase 6 Tester",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        uid = user.id

    token = create_access_token(uid)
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
            yield client, uid, created_session_ids
    finally:
        for sid in created_session_ids:
            await checkpointer.adelete_thread(f"session:{sid}")
            storage_provider.delete_session_dir(sid)
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id == uid))
            await db.commit()
        await pool.close()


@pytest.mark.asyncio
async def test_seed_demo_idempotency_reports_audio_cues_and_range_206() -> None:
    # Run seeder twice and verify zero duplicate rows created on second pass
    async with async_session_maker() as db:
        demo_user = await seed_demo_data(db)
        assert demo_user.email == DEMO_EMAIL
        assert not hasattr(demo_user, "is_demo")

        counts_first = {
            "sessions": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(InterviewSession)
                        .where(InterviewSession.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "turns": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(SessionTurn)
                        .join(InterviewSession, SessionTurn.session_id == InterviewSession.id)
                        .where(InterviewSession.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "reports": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(SessionReport)
                        .join(InterviewSession, SessionReport.session_id == InterviewSession.id)
                        .where(InterviewSession.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "stories": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(StoryBankEntry)
                        .where(StoryBankEntry.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "checklist": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(StudyChecklistItem)
                        .where(StudyChecklistItem.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
        }

    async with async_session_maker() as db:
        await seed_demo_data(db)
        counts_second = {
            "sessions": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(InterviewSession)
                        .where(InterviewSession.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "turns": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(SessionTurn)
                        .join(InterviewSession, SessionTurn.session_id == InterviewSession.id)
                        .where(InterviewSession.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "reports": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(SessionReport)
                        .join(InterviewSession, SessionReport.session_id == InterviewSession.id)
                        .where(InterviewSession.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "stories": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(StoryBankEntry)
                        .where(StoryBankEntry.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
            "checklist": int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(StudyChecklistItem)
                        .where(StudyChecklistItem.user_id == demo_user.id)
                    )
                ).scalar_one()
            ),
        }

    assert counts_second == counts_first

    seeded_ids = [
        SESSION_ID_TECH_VOICE_PARENT,
        SESSION_ID_TECH_VOICE_POLISH,
        SESSION_ID_BEHAVIORAL_EXAM,
        SESSION_ID_CASE_COACH,
    ]
    async with async_session_maker() as db:
        seeded_sessions = {
            s.id: s
            for s in (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id.in_(seeded_ids))
                )
            )
            .scalars()
            .all()
        }
        assert len(seeded_sessions) == 4
        assert sum(1 for s in seeded_sessions.values() if s.eval_mode == "exam") == 3
        assert sum(1 for s in seeded_sessions.values() if s.eval_mode == "coach") == 1
        assert {s.round_type for s in seeded_sessions.values()} == {
            "technical",
            "behavioral",
            "case_study",
        }
        for s in seeded_sessions.values():
            assert s.status == "completed"
            assert s.attempted_core_questions == 3
            assert s.question_plan and len(s.question_plan) == 3

        # Verify warmup/closing turns use question_index == -1
        all_seeded_turns = (
            await db.execute(
                select(SessionTurn)
                .where(SessionTurn.session_id.in_(seeded_ids))
                .order_by(SessionTurn.session_id, SessionTurn.turn_index)
            )
        ).scalars().all()
        non_core_turns = [t for t in all_seeded_turns if t.phase in ("warmup", "closing")]
        assert len(non_core_turns) > 0
        assert all(t.question_index == -1 for t in non_core_turns)

        # Verify voice parent + polish retake improvement, timestamps, and valid disk .webm clips
        reports = {
            r.session_id: r
            for r in (
                await db.execute(
                    select(SessionReport).where(SessionReport.session_id.in_(seeded_ids))
                )
            )
            .scalars()
            .all()
        }
        assert len(reports) == 4
        for rep in reports.values():
            assert len(rep.areas_of_improvement) >= 1

        parent_sess = seeded_sessions[SESSION_ID_TECH_VOICE_PARENT]
        polish_sess = seeded_sessions[SESSION_ID_TECH_VOICE_POLISH]
        parent_rep = reports[SESSION_ID_TECH_VOICE_PARENT]
        polish_rep = reports[SESSION_ID_TECH_VOICE_POLISH]

        assert polish_sess.parent_session_id == parent_sess.id
        assert polish_sess.retake_type == "polish"
        assert polish_sess.overall_score is not None and parent_sess.overall_score is not None
        assert polish_sess.overall_score > parent_sess.overall_score

        assert polish_rep.retake_comparison is not None
        assert polish_rep.retake_comparison["score_delta"] == (
            polish_sess.overall_score - parent_sess.overall_score
        )
        assert parent_rep.voice_delivery_metrics is not None
        assert polish_rep.voice_delivery_metrics is not None
        assert (
            polish_rep.voice_delivery_metrics["fillers_per_minute"]
            < parent_rep.voice_delivery_metrics["fillers_per_minute"]
        )
        assert (
            polish_rep.voice_delivery_metrics["total_filler_count"]
            < parent_rep.voice_delivery_metrics["total_filler_count"]
        )

        # Verify every voice turn .webm exists on disk with Cues/Duration and valid timestamps
        voice_turns = [
            t
            for t in all_seeded_turns
            if t.session_id in (SESSION_ID_TECH_VOICE_PARENT, SESSION_ID_TECH_VOICE_POLISH)
            and t.audio_path is not None
        ]
        assert len(voice_turns) >= 6
        for vt in voice_turns:
            abs_audio = storage_provider.resolve_path(vt.audio_path or "")
            assert abs_audio.is_file()
            fmt, codecs, probed_dur = await _probe_media_info(abs_audio)
            assert "webm" in fmt
            assert "opus" in codecs
            assert probed_dur > 1.0
            # Matroska/WebM Cues EBML ID (0x1C53BB6B) placed near front via -cues_to_front 1
            assert b"\x1c\x53\xbb\x6b" in abs_audio.read_bytes()[:4096]
            if vt.phase == "core":
                assert vt.word_timestamps and len(vt.word_timestamps) >= 10
                assert vt.word_timestamps[-1]["end_ms"] <= round(probed_dur * 1000)

        for rep in (parent_rep, polish_rep):
            assert len(rep.annotated_transcript) >= 3
            for seg in rep.annotated_transcript:
                assert seg["start_ms"] is not None and seg["end_ms"] is not None
                assert 0 <= seg["start_ms"] < seg["end_ms"]

    # Verify seeded account login + Range 206 playback + seeded stories/checklist via API
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD},
        )
        assert login.status_code == 200

        range_resp = await client.get(
            f"/api/audio/{SESSION_ID_TECH_VOICE_POLISH}/3",
            headers={"Range": "bytes=0-127"},
        )
        assert range_resp.status_code == 206
        assert range_resp.headers["content-type"].startswith("audio/webm")
        assert len(range_resp.content) == 128

        stories_resp = await client.get("/api/stories")
        assert stories_resp.status_code == 200
        stories = stories_resp.json()
        assert len(stories) >= 3

        checklist_resp = await client.get("/api/checklist")
        assert checklist_resp.status_code == 200
        checklist = checklist_resp.json()
        assert len(checklist) >= 5


@pytest.mark.asyncio
async def test_429_backoff_resilience_for_flash_lite_and_tts_fallback(monkeypatch) -> None:
    # 1. Core LLM Flash-Lite 429 exponential backoff + jitter (2s/4s/8s) with no model fallback
    class FakeRunnable:
        def __init__(self, thinking_level: str) -> None:
            self.thinking_level = thinking_level

        async def ainvoke(self, _messages):
            nonlocal failures_left
            recorded_calls.append((MODEL_FLASH_LITE, self.thinking_level))
            if failures_left > 0:
                failures_left -= 1
                raise GoogleRateLimitError("429 RESOURCE_EXHAUSTED")
            return success_payload

    class FakeModel:
        def __init__(self, thinking_level: str) -> None:
            self.thinking_level = thinking_level

        def with_structured_output(self, _schema, method="json_schema"):
            assert method == "json_schema"
            return FakeRunnable(self.thinking_level)

    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    # Case A: Live turn planning (medium) retries 3 times with jittered 2s/4s/8s then recovers
    recorded_calls: list[tuple[str, str]] = []
    failures_left = 3
    success_payload = SessionPlanOutput(
        questions=[
            PlannedQuestion(question="Explain CAP theorem.", competency="Arch", target_depth=3)
        ]
    )
    with (
        patch(
            "app.services.gemini_client.get_llm",
            side_effect=lambda thinking_level: FakeModel(thinking_level),
        ),
        patch("app.services.gemini_client.asyncio.sleep", side_effect=fake_sleep),
    ):
        plan_res = await ainvoke_with_retry(
            ["plan"],
            thinking_level="medium",
            structured_schema=SessionPlanOutput,
        )
    assert isinstance(plan_res, SessionPlanOutput)
    assert len(sleep_delays) == 3
    assert 2.1 <= sleep_delays[0] <= 2.5
    assert 4.1 <= sleep_delays[1] <= 4.5
    assert 8.1 <= sleep_delays[2] <= 8.5
    assert recorded_calls == [(MODEL_FLASH_LITE, "medium")] * 4

    # Case B: Post-interview grading (high + Semaphore) exhausts 429s cleanly with NO fallback
    sleep_delays.clear()
    recorded_calls.clear()
    failures_left = 10
    success_payload = RedFlagsResult(red_flags=[])
    with (
        patch(
            "app.services.gemini_client.get_llm",
            side_effect=lambda thinking_level: FakeModel(thinking_level),
        ),
        patch("app.services.gemini_client.asyncio.sleep", side_effect=fake_sleep),
        pytest.raises(GoogleRateLimitError),
    ):
        await ainvoke_with_retry(
            ["scan"],
            thinking_level="high",
            structured_schema=RedFlagsResult,
            use_semaphore=True,
        )
    assert len(sleep_delays) == 3
    assert 2.1 <= sleep_delays[0] <= 2.5
    assert 4.1 <= sleep_delays[1] <= 4.5
    assert 8.1 <= sleep_delays[2] <= 8.5
    assert recorded_calls == [(MODEL_FLASH_LITE, "high")] * 4

    # 2. Rime Mist v3 TTS 429 retries 3 times with jittered 1s/2s/4s backoff (no model fallback)
    monkeypatch.setattr(settings, "rime_api_key", "test-rime-key")
    monkeypatch.setattr(settings, "rime_tts_url", DEFAULT_RIME_TTS_URL)

    tts_sleep: list[float] = []
    tts_posts: list[tuple[str, str]] = []

    async def fake_tts_sleep(delay: float) -> None:
        tts_sleep.append(delay)

    def mock_rime_429(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tts_posts.append((str(request.url), str(body.get("speaker"))))
        return httpx.Response(429, text="rate limited")

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_rime_429)) as tts_client:
        with (
            patch("app.services.tts_service.asyncio.sleep", side_effect=fake_tts_sleep),
            pytest.raises(TTSSynthesisError) as exc_tts_429,
        ):
            await synthesize_speech("Welcome to Chisel.", "friendly_peer", client=tts_client)

    assert exc_tts_429.value.reason == "rate_limited"
    assert len(tts_sleep) == 3
    assert 1.1 <= tts_sleep[0] <= 1.4
    assert 2.1 <= tts_sleep[1] <= 2.4
    assert 4.1 <= tts_sleep[2] <= 4.4
    assert tts_posts == [(DEFAULT_RIME_TTS_URL, "blossom")] * 4

    # Non-retryable 401/402 fails fast with 0 retries -> TTSSynthesisError("tts_unavailable")
    tts_sleep.clear()
    tts_posts.clear()

    def mock_rime_402(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tts_posts.append((str(request.url), str(body.get("speaker"))))
        return httpx.Response(402, text="payment required")

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_rime_402)) as tts_client:
        with (
            patch("app.services.tts_service.asyncio.sleep", side_effect=fake_tts_sleep),
            pytest.raises(TTSSynthesisError) as exc_tts_402,
        ):
            await synthesize_speech("Welcome to Chisel.", "bar_raiser", client=tts_client)

    assert exc_tts_402.value.reason == "tts_unavailable"
    assert tts_sleep == []
    assert tts_posts == [(DEFAULT_RIME_TTS_URL, "falcon")]


@pytest.mark.asyncio
async def test_stt_429_retry_cleanup_and_voice_sse_tts_fallback(tmp_path, monkeypatch) -> None:
    # 1. STT retries 429 with 2s/4s/8s and deletes uploaded file even after transient errors
    sample_audio = tmp_path / "sample.webm"
    sample_audio.write_bytes(b"webm-payload")
    deleted_files: list[str] = []
    stt_attempts = 0
    stt_delays: list[float] = []

    class FakeFiles:
        async def upload(self, *, file, config=None):
            assert config == {"mime_type": "audio/webm"}
            return SimpleNamespace(name="files/stt-429", uri="gs://stt-429", mime_type="audio/webm")

        async def delete(self, *, name):
            deleted_files.append(name)

    class FakeSttInteractions:
        async def create(self, **kwargs):
            nonlocal stt_attempts
            assert kwargs["model"] == MODEL_TRANSCRIBE
            stt_attempts += 1
            if stt_attempts <= 3:
                raise GoogleRateLimitError("429 RESOURCE_EXHAUSTED")
            return SimpleNamespace(output_text="We used Redis singleflight.", steps=[])

    class FakeSttClient:
        class aio:
            files = FakeFiles()
            interactions = FakeSttInteractions()

    async def fake_stt_sleep(delay: float) -> None:
        stt_delays.append(delay)

    with (
        patch("app.services.stt_service.create_genai_client", return_value=FakeSttClient()),
        patch("app.services.stt_service.asyncio.sleep", side_effect=fake_stt_sleep),
    ):
        tx = await transcribe_live(sample_audio, custom_vocab=["Redis", "singleflight"])

    assert tx == "We used Redis singleflight."
    assert stt_delays == [2.0, 4.0, 8.0]
    assert deleted_files == ["files/stt-429"]

    # 2. Voice /start and /turn emit tts_fallback cleanly when both TTS models 429
    async with _live_client_with_checkpointer() as (client, _uid, created_ids):
        with patch(
            "app.api.sessions.ainvoke_with_retry",
            new=AsyncMock(side_effect=RuntimeError("skip titling")),
        ):
            create_resp = await client.post(
                "/api/sessions",
                json={
                    "modality": "voice",
                    "eval_mode": "coach",
                    "round_type": "technical",
                    "persona": "friendly_peer",
                    "company_style": "none",
                    "candidate_level": "mid",
                    "target_level": "mid",
                    "adaptive_difficulty": False,
                    "length_preset": "sprint_10m",
                    "time_limit_sec": 60,
                    "think_time_sec": 6,
                    "warmup_enabled": False,
                    "topic": "Redis",
                },
            )
        assert create_resp.status_code == 201
        sid = create_resp.json()["session_id"]
        created_ids.append(sid)

        # 2. Voice /start emits tts_fallback(rate_limited) when Rime 429 retries exhaust;
        # Voice /turn emits tts_fallback(tts_unavailable) immediately on 401;
        # Partial-turn crash recovery re-synthesizes TTS without re-running LLM;
        # end_early never calls TTS.
        monkeypatch.setattr(settings, "rime_api_key", "test-rime-key")
        monkeypatch.setattr(settings, "rime_tts_url", DEFAULT_RIME_TTS_URL)

        plan = SessionPlanOutput(
            questions=[
                PlannedQuestion(
                    question="Explain Redis eviction.", competency="Depth", target_depth=3
                )
            ]
        )

        async def fast_sleep(_delay: float) -> None:
            return None

        start_posts = 0

        def mock_start_429(_request: httpx.Request) -> httpx.Response:
            nonlocal start_posts
            start_posts += 1
            return httpx.Response(429, text="rate limited")

        try:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(mock_start_429)
            ) as tts_client:
                app.state.tts_http_client = tts_client
                with (
                    patch(
                        "app.graphs.live_interview.nodes.ainvoke_with_retry",
                        new=AsyncMock(return_value=plan),
                    ),
                    patch("app.services.tts_service.asyncio.sleep", side_effect=fast_sleep),
                ):
                    start_resp = await client.post(f"/api/sessions/{sid}/start")

            assert start_resp.status_code == 200
            assert start_posts == 4
            start_events = _parse_sse(start_resp.text)
            assert [name for name, _ in start_events] == [
                "interviewer_text",
                "tts_fallback",
                "done",
            ]
            assert dict(start_events)["tts_fallback"] == {
                "reason": "rate_limited",
                "enable_captions": True,
            }

            # /turn hitting 401 fails fast with 1 call (0 retries) -> tts_unavailable
            turn_posts = 0

            def mock_turn_401(_request: httpx.Request) -> httpx.Response:
                nonlocal turn_posts
                turn_posts += 1
                return httpx.Response(401, text="invalid key")

            turn_dec = TurnDecision(
                turn_classification="answer",
                should_probe=True,
                difficulty_delta=0,
                coach_feedback="Dig into memory limits.",
                interviewer_reply="How do you bound Redis memory usage?",
            )
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(mock_turn_401)
            ) as tts_client:
                app.state.tts_http_client = tts_client
                with (
                    patch(
                        "app.graphs.live_interview.nodes.ainvoke_with_retry",
                        new=AsyncMock(return_value=turn_dec),
                    ),
                    patch("app.services.tts_service.asyncio.sleep", side_effect=fast_sleep),
                ):
                    turn_401_resp = await client.post(
                        f"/api/sessions/{sid}/turn",
                        data={"action_type": "answer", "text": "We configure allkeys-lru."},
                    )
            assert turn_401_resp.status_code == 200
            assert turn_posts == 1
            turn_401_events = _parse_sse(turn_401_resp.text)
            assert dict(turn_401_events)["tts_fallback"] == {
                "reason": "tts_unavailable",
                "enable_captions": True,
            }

            # Partial-turn crash recovery still synthesizes Rime TTS without re-running LLM
            from langgraph.types import Command

            graph = app.state.live_interview_graph
            cfg = {"configurable": {"thread_id": f"session:{sid}"}}
            recovery_dec = TurnDecision(
                turn_classification="answer",
                should_probe=False,
                difficulty_delta=0,
                coach_feedback="Good wrap-up.",
                interviewer_reply="That wraps up our core questions. What questions do you have?",
            )
            with patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
                new=AsyncMock(return_value=recovery_dec),
            ):
                await graph.ainvoke(
                    Command(
                        resume={
                            "text": "We set maxmemory and alert at 80 percent.",
                            "action_type": "answer",
                            "audio_path": None,
                            "duration_sec": None,
                            "scratchpad_snapshot": None,
                            "timed_out": False,
                        }
                    ),
                    config=cfg,
                )

            rec_wav = (
                b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
                b"\x01\x00\x01\x00\xc0\x5d\x00\x00\x80\xbb\x00\x00"
                b"\x02\x00\x10\x00data\x00\x00\x00\x00"
            )

            def mock_rec_tts(_request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, content=rec_wav)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(mock_rec_tts)
            ) as tts_client:
                app.state.tts_http_client = tts_client
                with patch(
                    "app.graphs.live_interview.nodes.ainvoke_with_retry",
                    new=AsyncMock(side_effect=AssertionError("Must not re-run LLM on recovery")),
                ):
                    rec_resp = await client.post(
                        f"/api/sessions/{sid}/turn",
                        data={
                            "action_type": "answer",
                            "text": "We set maxmemory and alert at 80 percent.",
                        },
                    )
            assert rec_resp.status_code == 200
            rec_events = _parse_sse(rec_resp.text)
            assert [name for name, _ in rec_events] == [
                "transcript",
                "coach_feedback",
                "interviewer_text",
                "tts_audio",
                "done",
            ]

            # end_early must NEVER call TTS or emit tts_fallback
            end_tts_calls = 0

            def mock_end_no_tts(_request: httpx.Request) -> httpx.Response:
                nonlocal end_tts_calls
                end_tts_calls += 1
                return httpx.Response(200, content=rec_wav)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(mock_end_no_tts)
            ) as tts_client:
                app.state.tts_http_client = tts_client
                end_resp = await client.post(
                    f"/api/sessions/{sid}/turn",
                    data={"action_type": "end_early"},
                )
            assert end_resp.status_code == 200
            assert end_tts_calls == 0
            end_names = [name for name, _ in _parse_sse(end_resp.text)]
            assert "tts_audio" not in end_names
            assert "tts_fallback" not in end_names
        finally:
            app.state.tts_http_client = None

        # Check post-interview unhandled error marks session failed cleanly
        async with async_session_maker() as db:
            row = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == uuid.UUID(sid))
                )
            ).scalar_one()
            row.status = "evaluating"
            await db.commit()

        with patch(
            "app.graphs.post_interview.nodes.ainvoke_with_retry",
            new=AsyncMock(side_effect=RuntimeError("Fatal grading failure")),
        ):
            await run_post_interview_evaluation(uuid.UUID(sid), ended_early=False)

        failed_detail = (await client.get(f"/api/sessions/{sid}")).json()
        assert failed_detail["status"] == "failed"

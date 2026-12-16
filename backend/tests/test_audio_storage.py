import base64
import json
import math
import struct
import uuid
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.storage import LocalStorageProvider, _run_cmd
from app.db.models import InterviewSession, SessionTurn, User
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.graphs.live_interview.state import PlannedQuestion, SessionPlanOutput, TurnDecision
from app.main import app
from app.services.tts_service import (
    MODEL_TTS_FALLBACK,
    MODEL_TTS_PRIMARY,
    get_voice_and_style,
    synthesize_speech,
)


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


def _make_sine_wav_bytes(duration_sec: float = 1.0, sample_rate: int = 16000) -> bytes:
    """Create valid PCM WAV audio bytes in memory without external fixtures."""
    import io

    num_samples = int(duration_sec * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_samples):
            val = int(8000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


async def _make_webm_opus_bytes(tmp_dir: Path, duration_sec: float = 1.0) -> bytes:
    wav_path = tmp_dir / "source.wav"
    webm_path = tmp_dir / "source.webm"
    wav_path.write_bytes(_make_sine_wav_bytes(duration_sec))
    code, _out, err = await _run_cmd(
        "ffmpeg",
        "-y",
        "-i",
        str(wav_path),
        "-c:a",
        "libopus",
        str(webm_path),
    )
    assert code == 0, err.decode("utf-8", errors="replace")
    return webm_path.read_bytes()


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
async def _voice_app_clients():
    email_a = f"phase4-a-{uuid.uuid4().hex[:10]}@example.com"
    email_b = f"phase4-b-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user_a = User(
            email=email_a,
            password_hash=hash_password("testpassword123"),
            display_name="Voice Tester A",
            is_demo=False,
        )
        user_b = User(
            email=email_b,
            password_hash=hash_password("testpassword123"),
            display_name="Voice Tester B",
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
        with patch("app.api.sessions.run_post_interview_evaluation", new=AsyncMock()):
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
                    yield client_a, client_b, uid_a, created_session_ids
    finally:
        for sid in created_session_ids:
            await checkpointer.adelete_thread(f"session:{sid}")
            from app.core.storage import storage_provider

            storage_provider.delete_session_dir(sid)
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id.in_([uid_a, uid_b])))
            await db.commit()
        await pool.close()


@pytest.mark.asyncio
async def test_storage_remux_transcode_ffprobe_and_temp_cleanup(tmp_path: Path) -> None:
    provider = LocalStorageProvider(base_dir=tmp_path / "storage")
    session_id = uuid.uuid4()

    # 1. Lossless WebM/Opus remux path
    webm_bytes = await _make_webm_opus_bytes(tmp_path, duration_sec=1.2)
    rel1, dur1 = await provider.save_turn_audio(session_id, 1, webm_bytes, filename="turn.webm")
    assert rel1 == f"sessions/{session_id}/turn_1.webm"
    assert 0.9 <= dur1 <= 1.6
    abs1 = provider.resolve_path(rel1)
    assert abs1.is_file()
    assert abs1.stat().st_size > 0

    # 2. Non-WebM (WAV) transcode path via libopus
    wav_bytes = _make_sine_wav_bytes(duration_sec=1.1)
    rel2, dur2 = await provider.save_turn_audio(session_id, 2, wav_bytes, filename="clip.wav")
    assert rel2 == f"sessions/{session_id}/turn_2.webm"
    assert 0.8 <= dur2 <= 1.5

    # Verify zero leftover raw temp files inside the session directory
    session_files = sorted(p.name for p in abs1.parent.iterdir())
    assert session_files == ["turn_1.webm", "turn_2.webm"]

    # 3. Clean deletion
    provider.delete_session_dir(session_id)
    assert not abs1.parent.exists()


@pytest.mark.asyncio
async def test_tts_persona_mapping_and_429_fallback() -> None:
    assert get_voice_and_style("friendly_peer") == ("Kore", "warm, encouraging")
    assert get_voice_and_style("skeptical_hiring_manager") == ("Charon", "direct, mildly skeptical")
    assert get_voice_and_style("startup_founder") == ("Puck", "crisp, fast-paced")
    assert get_voice_and_style("bar_raiser") == ("Fenrir", "calm, authoritative")
    assert get_voice_and_style("bar_raiser", action_type="timeout_transition") == (
        "Fenrir",
        "polite, smoothly interjecting",
    )

    sample_wav = _make_sine_wav_bytes(0.2)
    sample_b64 = base64.b64encode(sample_wav).decode("ascii")

    class FakeRateLimitError(Exception):
        status_code = 429

    class FakeAudioOutput:
        def __init__(self, data: str) -> None:
            self.data = data
            self.mime_type = "audio/wav"

    class FakeInteraction:
        def __init__(self, data: str) -> None:
            self.output_audio = FakeAudioOutput(data)

    models_called: list[str] = []
    sleep_delays: list[float] = []

    class FakeInteractions:
        async def create(self, **kwargs):
            models_called.append(kwargs["model"])
            assert kwargs["stream"] is False
            assert kwargs["response_format"] == {"type": "audio"}
            assert kwargs["generation_config"] == {"speech_config": [{"voice": "Charon"}]}
            if kwargs["model"] == MODEL_TTS_PRIMARY:
                raise FakeRateLimitError("429 RESOURCE_EXHAUSTED")
            return FakeInteraction(sample_b64)

    class FakeAio:
        interactions = FakeInteractions()

    class FakeClient:
        aio = FakeAio()

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    with (
        patch("app.services.tts_service.create_tts_client", return_value=FakeClient()),
        patch("app.services.tts_service.asyncio.sleep", side_effect=fake_sleep),
    ):
        res = await synthesize_speech("Tell me more.", "skeptical_hiring_manager")

    assert res is not None
    assert res.audio_bytes == sample_wav
    assert res.audio_bytes[:4] == b"RIFF"
    assert res.model_used == MODEL_TTS_FALLBACK
    assert sleep_delays == [2.0, 4.0, 8.0]
    assert models_called == [
        MODEL_TTS_PRIMARY,
        MODEL_TTS_PRIMARY,
        MODEL_TTS_PRIMARY,
        MODEL_TTS_PRIMARY,
        MODEL_TTS_FALLBACK,
    ]

    # When BOTH models exhaust 429 -> returns None (triggers tts_fallback)
    class Always429Interactions:
        async def create(self, **_kwargs):
            raise FakeRateLimitError("429 RESOURCE_EXHAUSTED")

    class Always429Client:
        class aio:
            interactions = Always429Interactions()

    with (
        patch("app.services.tts_service.create_tts_client", return_value=Always429Client()),
        patch("app.services.tts_service.asyncio.sleep", side_effect=fake_sleep),
    ):
        exhausted = await synthesize_speech("Hello", "friendly_peer")
    assert exhausted is None


@pytest.mark.asyncio
async def test_voice_start_turn_and_audio_range_206_with_ownership(tmp_path: Path) -> None:
    sample_wav = _make_sine_wav_bytes(0.2)
    sample_b64 = base64.b64encode(sample_wav).decode("ascii")
    webm_upload = await _make_webm_opus_bytes(tmp_path, duration_sec=1.0)

    async with _voice_app_clients() as (client_a, client_b, _uid_a, created_ids):
        with patch(
            "app.api.sessions.ainvoke_with_retry_and_fallback",
            new=AsyncMock(side_effect=RuntimeError("skip titling")),
        ):
            create_resp = await client_a.post(
                "/api/sessions",
                json={
                    "modality": "voice",
                    "eval_mode": "coach",
                    "round_type": "technical",
                    "persona": "bar_raiser",
                    "company_style": "none",
                    "candidate_level": "mid",
                    "target_level": "senior",
                    "adaptive_difficulty": False,
                    "length_preset": "sprint_10m",
                    "time_limit_sec": 120,
                    "think_time_sec": 6,
                    "warmup_enabled": False,
                    "topic": "Redis Caching",
                },
            )
        assert create_resp.status_code == 201
        sid = create_resp.json()["session_id"]
        created_ids.append(sid)

        plan = SessionPlanOutput(
            questions=[
                PlannedQuestion(
                    question="How do you prevent cache stampedes?",
                    competency="Architectural Depth",
                    target_depth=4,
                ),
                PlannedQuestion(
                    question="How do you handle Redis failover?",
                    competency="Edge Cases & Reliability",
                    target_depth=4,
                ),
                PlannedQuestion(
                    question="How do you bound stale reads?",
                    competency="Trade-off Analysis",
                    target_depth=4,
                ),
            ]
        )

        from app.services.tts_service import TtsSynthesisResult

        tts_payload = TtsSynthesisResult(
            audio_bytes=sample_wav,
            audio_base64=sample_b64,
            mime_type="audio/wav",
            model_used=MODEL_TTS_PRIMARY,
        )

        # 1. Voice /start emits interviewer_text, tts_audio, done
        with (
            patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
                new=AsyncMock(return_value=plan),
            ),
            patch("app.api.sessions.synthesize_speech", new=AsyncMock(return_value=tts_payload)),
        ):
            start_resp = await client_a.post(f"/api/sessions/{sid}/start")
        assert start_resp.status_code == 200
        start_events = _parse_sse(start_resp.text)
        assert [ev[0] for ev in start_events] == ["interviewer_text", "tts_audio", "done"]
        assert dict(start_events)["tts_audio"]["mime_type"] == "audio/wav"

        # 2. Voice /turn with audio upload -> remuxes turn_1.webm, STT Pass 1, tts_fallback
        turn_decision = TurnDecision(
            turn_classification="answer",
            should_probe=False,
            difficulty_delta=0,
            coach_feedback="Good mention of singleflight.",
            interviewer_reply="Next question: How do you handle Redis failover?",
        )
        with (
            patch(
                "app.api.sessions.transcribe_live",
                new=AsyncMock(return_value="We used singleflight request coalescing in Go."),
            ) as mock_stt,
            patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry_and_fallback",
                new=AsyncMock(return_value=turn_decision),
            ),
            patch("app.api.sessions.synthesize_speech", new=AsyncMock(return_value=None)),
        ):
            turn_resp = await client_a.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "timed_out": "true"},
                files={"audio": ("answer.webm", webm_upload, "audio/webm")},
            )
        assert turn_resp.status_code == 200
        assert mock_stt.await_count == 1
        turn_events = _parse_sse(turn_resp.text)
        turn_event_names = [ev[0] for ev in turn_events]
        assert turn_event_names == [
            "transcript",
            "coach_feedback",
            "interviewer_text",
            "tts_fallback",
            "done",
        ]
        turn_map = dict(turn_events)
        assert turn_map["transcript"] == {
            "turn_index": 1,
            "text": "We used singleflight request coalescing in Go.",
        }
        assert turn_map["tts_fallback"] == {"reason": "rate_limited", "enable_captions": True}

        # Verify persisted candidate turn_index matches audio_path turn_1.webm
        async with async_session_maker() as db:
            cand_turn = (
                await db.execute(
                    select(SessionTurn).where(
                        SessionTurn.session_id == uuid.UUID(sid),
                        SessionTurn.turn_index == 1,
                    )
                )
            ).scalar_one()
            assert cand_turn.audio_path == f"sessions/{sid}/turn_1.webm"
            assert cand_turn.duration_sec is not None and cand_turn.duration_sec > 0.7

        # 3. GET /api/audio/{session_id}/{turn_index} ownership, 200, and Range 206
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
            unauth_audio = await anon.get(f"/api/audio/{sid}/1")
            assert unauth_audio.status_code == 401

        other_audio = await client_b.get(f"/api/audio/{sid}/1")
        assert other_audio.status_code == 404

        full_audio = await client_a.get(f"/api/audio/{sid}/1")
        assert full_audio.status_code == 200
        assert full_audio.headers["content-type"].startswith("audio/webm")
        assert full_audio.headers.get("accept-ranges") == "bytes"
        full_bytes = full_audio.content
        assert len(full_bytes) > 100

        range_audio = await client_a.get(
            f"/api/audio/{sid}/1",
            headers={"Range": "bytes=0-63"},
        )
        assert range_audio.status_code == 206
        assert range_audio.headers["content-range"] == f"bytes 0-63/{len(full_bytes)}"
        assert range_audio.content == full_bytes[:64]

        # 4. end_early in Voice Mode must NEVER emit interviewer_text or tts_audio
        end_resp = await client_a.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "end_early"},
        )
        assert end_resp.status_code == 200
        end_names = [ev[0] for ev in _parse_sse(end_resp.text)]
        assert "interviewer_text" not in end_names
        assert "tts_audio" not in end_names
        assert "tts_fallback" not in end_names

        # Verify session row cleanup on test teardown leaves no orphaned DB rows
        async with async_session_maker() as db:
            sess_row = (
                await db.execute(
                    select(InterviewSession).where(InterviewSession.id == uuid.UUID(sid))
                )
            ).scalar_one()
            assert sess_row.attempted_core_questions == 1

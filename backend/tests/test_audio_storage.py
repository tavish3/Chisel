import base64
import io
import json
import math
import struct
import uuid
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.storage import LocalStorageProvider, _run_cmd, storage_provider
from app.db.models import InterviewSession, SessionTurn, User
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.graphs.live_interview.state import PlannedQuestion, SessionPlanOutput, TurnDecision
from app.main import app
from app.services.tts_service import (
    DEFAULT_RIME_TTS_URL,
    TTSSynthesisError,
    TtsSynthesisResult,
    chunk_tts_text,
    create_tts_http_client,
    get_rime_speaker,
    synthesize_speech,
)


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


def _make_sine_wav_bytes(
    duration_sec: float = 1.0,
    sample_rate: int = 24000,
    *,
    placeholder_sizes: bool = False,
) -> bytes:
    """Create valid 24kHz mono 16-bit PCM WAV bytes (optionally with streaming 0xFFFFFFFF sizes)."""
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
    raw = bytearray(buf.getvalue())
    if placeholder_sizes:
        # Simulate streaming WAV headers with 0xFFFFFFFF RIFF and data chunk sizes
        raw[4:8] = b"\xff\xff\xff\xff"
        data_idx = raw.find(b"data")
        assert data_idx != -1
        raw[data_idx + 4 : data_idx + 8] = b"\xff\xff\xff\xff"
    return bytes(raw)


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
async def test_rime_tts_persona_mapping_chunking_and_resilience(monkeypatch) -> None:
    assert get_rime_speaker("friendly_peer") == "blossom"
    assert get_rime_speaker("skeptical_hiring_manager") == "gulch"
    assert get_rime_speaker("startup_founder") == "ironwood"
    assert get_rime_speaker("bar_raiser") == "falcon"
    assert get_rime_speaker("unknown_persona") == "luna"

    monkeypatch.setattr(settings, "rime_api_key", "test-rime-key")
    monkeypatch.setattr(settings, "rime_tts_url", DEFAULT_RIME_TTS_URL)

    # Empty text skips HTTP cleanly
    assert await synthesize_speech("   \n ", "friendly_peer") is None

    # 0. Default shared client uses spec timeouts
    default_client = create_tts_http_client()
    try:
        assert default_client.timeout.connect == 5.0
        assert default_client.timeout.read == 20.0
        assert default_client.timeout.write == 10.0
        assert default_client.timeout.pool == 5.0
    finally:
        await default_client.aclose()

    # 1. All 4 personas send exact Rime Mist v3 contract with no speed/bracket overrides
    short_wav = _make_sine_wav_bytes(0.1, sample_rate=24000)
    seen_requests: list[dict] = []

    def mock_personas_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, content=short_wav)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_personas_handler)) as client:
        for persona, expected_speaker in (
            ("friendly_peer", "blossom"),
            ("skeptical_hiring_manager", "gulch"),
            ("startup_founder", "ironwood"),
            ("bar_raiser", "falcon"),
        ):
            res = await synthesize_speech(
                "Walk me through your approach.",
                persona,
                action_type="timeout_transition",
                client=client,
            )
            assert res is not None
            assert res.speaker == expected_speaker
            assert res.mime_type == "audio/wav"
            assert res.audio_bytes == short_wav

    assert len(seen_requests) == 4
    for req, expected_speaker in zip(
        seen_requests, ("blossom", "gulch", "ironwood", "falcon"), strict=True
    ):
        assert req["url"] == "https://mist.api.rime.ai/"
        assert req["headers"]["authorization"] == "Bearer test-rime-key"
        assert req["headers"]["content-type"] == "application/json"
        assert req["headers"]["accept"] == "audio/wav"
        assert req["json"] == {
            "speaker": expected_speaker,
            "text": "Walk me through your approach.",
            "samplingRate": 24000,
            "lang": "en",
        }
        for forbidden_key in (
            "modelId",
            "timeScaleFactor",
            "speedAlpha",
            "pauseBetweenBrackets",
            "phonemizeBetweenBrackets",
            "inlineSpeedAlpha",
        ):
            assert forbidden_key not in req["json"]

    # 1b. Single-chunk streaming WAV with 0xFFFFFFFF headers is normalized to exact sizes
    single_placeholder_wav = _make_sine_wav_bytes(0.1, sample_rate=24000, placeholder_sizes=True)

    def mock_single_placeholder(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=single_placeholder_wav)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(mock_single_placeholder)
    ) as client:
        norm_res = await synthesize_speech("Short prompt.", "friendly_peer", client=client)
    assert norm_res is not None
    assert norm_res.audio_bytes == short_wav
    assert int.from_bytes(norm_res.audio_bytes[4:8], "little") == len(norm_res.audio_bytes) - 8
    with wave.open(io.BytesIO(norm_res.audio_bytes), "rb") as wf:
        assert wf.getnframes() == int(0.1 * 24000)

    # 2b. Verify chunk_tts_text fallback chain (sentence -> clause -> whitespace -> hard slice)
    sentence_text = ("First sentence. " * 60) + ("Second sentence? " * 40)
    sent_chunks = chunk_tts_text(sentence_text)
    assert len(sent_chunks) >= 2
    assert all(1 <= len(c) <= 950 and c.endswith((".", "?")) for c in sent_chunks[:-1])

    clause_text = ("clause item with details, " * 55).rstrip(", ")
    clause_chunks = chunk_tts_text(clause_text)
    assert len(clause_chunks) >= 2
    assert all(1 <= len(c) <= 950 for c in clause_chunks)
    assert clause_chunks[0].endswith(",")

    unbreakable = "x" * 2000
    hard_chunks = chunk_tts_text(unbreakable)
    assert [len(c) for c in hard_chunks] == [950, 950, 100]

    # 2. >1,000-char text (including single long sentence without punctuation) chunks <=950
    # and stitches streaming WAV chunks (with 0xFFFFFFFF sizes) into one valid 24kHz mono WAV
    long_unpunctuated = " ".join(["distributed"] * 120)  # ~1439 chars, zero punctuation
    assert len(long_unpunctuated) > 1000
    unpunct_chunks = chunk_tts_text(long_unpunctuated)
    assert len(unpunct_chunks) >= 2
    assert all(1 <= len(c) <= 950 for c in unpunct_chunks)
    assert " ".join(unpunct_chunks) == long_unpunctuated

    chunk_wav_placeholder = _make_sine_wav_bytes(0.1, sample_rate=24000, placeholder_sizes=True)
    # Also test a chunk using 0x00000000 placeholder data chunk size
    chunk_wav_zero = bytearray(chunk_wav_placeholder)
    d_idx = chunk_wav_zero.find(b"data")
    chunk_wav_zero[d_idx + 4 : d_idx + 8] = b"\x00\x00\x00\x00"

    chunk_payloads = [chunk_wav_placeholder, bytes(chunk_wav_zero)]
    chunk_texts_sent: list[str] = []

    def mock_chunked_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        chunk_texts_sent.append(body["text"])
        idx = min(len(chunk_texts_sent) - 1, len(chunk_payloads) - 1)
        return httpx.Response(200, content=chunk_payloads[idx])

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_chunked_handler)) as client:
        stitched_res = await synthesize_speech(long_unpunctuated, "bar_raiser", client=client)

    assert stitched_res is not None
    assert len(chunk_texts_sent) == len(unpunct_chunks)
    assert all(len(c) <= 950 for c in chunk_texts_sent)
    assert stitched_res.audio_bytes[:4] == b"RIFF"
    riff_declared_size = int.from_bytes(stitched_res.audio_bytes[4:8], "little")
    assert riff_declared_size == len(stitched_res.audio_bytes) - 8
    with wave.open(io.BytesIO(stitched_res.audio_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() == int(0.1 * 24000) * len(unpunct_chunks)

    # 3. 429 triggers 3 retries with jittered 1s/2s/4s backoff -> TTSSynthesisError("rate_limited")
    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    post_calls = 0

    def mock_429_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal post_calls
        post_calls += 1
        return httpx.Response(429, text="rate limited")

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_429_handler)) as client:
        with (
            patch("app.services.tts_service.asyncio.sleep", side_effect=fake_sleep),
            pytest.raises(TTSSynthesisError) as exc_429,
        ):
            await synthesize_speech("Tell me more.", "skeptical_hiring_manager", client=client)
    assert exc_429.value.reason == "rate_limited"
    assert post_calls == 4
    assert len(sleep_delays) == 3
    assert 1.1 <= sleep_delays[0] <= 1.4
    assert 2.1 <= sleep_delays[1] <= 2.4
    assert 4.1 <= sleep_delays[2] <= 4.4

    # 4. TimeoutException retries 3 times then raises TTSSynthesisError("tts_unavailable")
    sleep_delays.clear()
    post_calls = 0

    def mock_timeout_handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_calls
        post_calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_timeout_handler)) as client:
        with (
            patch("app.services.tts_service.asyncio.sleep", side_effect=fake_sleep),
            pytest.raises(TTSSynthesisError) as exc_to,
        ):
            await synthesize_speech("Timeout check.", "friendly_peer", client=client)
    assert exc_to.value.reason == "tts_unavailable"
    assert post_calls == 4
    assert len(sleep_delays) == 3

    # 5. 401/402 fails fast with 0 retries (1 HTTP call total)
    for err_status in (401, 402):
        sleep_delays.clear()
        post_calls = 0

        def mock_client_err_handler(_request: httpx.Request, status=err_status) -> httpx.Response:
            nonlocal post_calls
            post_calls += 1
            return httpx.Response(status, text="unauthorized")

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(mock_client_err_handler)
        ) as client:
            with (
                patch("app.services.tts_service.asyncio.sleep", side_effect=fake_sleep),
                pytest.raises(TTSSynthesisError) as exc_auth,
            ):
                await synthesize_speech("Auth check.", "friendly_peer", client=client)
        assert exc_auth.value.reason == "tts_unavailable"
        assert post_calls == 1
        assert sleep_delays == []

    # 6. Missing RIME_API_KEY fails fast with 0 retries and 0 HTTP calls
    monkeypatch.setattr(settings, "rime_api_key", "")
    post_calls = 0

    def mock_should_not_run(_request: httpx.Request) -> httpx.Response:
        nonlocal post_calls
        post_calls += 1
        return httpx.Response(200, content=short_wav)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_should_not_run)) as client:
        with pytest.raises(TTSSynthesisError) as exc_nokey:
            await synthesize_speech("Missing key check.", "friendly_peer", client=client)
    assert exc_nokey.value.reason == "tts_unavailable"
    assert post_calls == 0

    # 7. FastAPI lifespan creates and closes shared app.state.tts_http_client cleanly
    from app.main import lifespan

    try:
        async with lifespan(app):
            shared_client = app.state.tts_http_client
            assert isinstance(shared_client, httpx.AsyncClient)
            assert not shared_client.is_closed
        assert shared_client.is_closed
        assert app.state.tts_http_client is None
    finally:
        app.state.tts_http_client = None


@pytest.mark.asyncio
async def test_voice_start_turn_and_audio_range_206_with_ownership(tmp_path: Path) -> None:
    sample_wav = _make_sine_wav_bytes(0.2)
    sample_b64 = base64.b64encode(sample_wav).decode("ascii")
    webm_upload = await _make_webm_opus_bytes(tmp_path, duration_sec=1.0)

    async with _voice_app_clients() as (client_a, client_b, _uid_a, created_ids):
        with patch(
            "app.api.sessions.ainvoke_with_retry",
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

        tts_payload = TtsSynthesisResult(
            audio_bytes=sample_wav,
            audio_base64=sample_b64,
            mime_type="audio/wav",
            speaker="falcon",
        )

        # 1. Voice /start emits interviewer_text, tts_audio, done
        with (
            patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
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
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
                new=AsyncMock(return_value=turn_decision),
            ),
            patch(
                "app.api.sessions.synthesize_speech",
                new=AsyncMock(side_effect=TTSSynthesisError("rate_limited")),
            ),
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

        # 3b. Blank "Done Speaking" (silent audio -> empty Pass 1 STT, timed_out=false) must NOT
        # advance the interview, must remove the temporary silent file, and must emit a 422 error
        with (
            patch("app.api.sessions.transcribe_live", new=AsyncMock(return_value="   ")),
            patch(
                "app.graphs.live_interview.nodes.ainvoke_with_retry",
                new=AsyncMock(side_effect=AssertionError("Must not invoke LLM on silent turn")),
            ),
        ):
            silent_resp = await client_a.post(
                f"/api/sessions/{sid}/turn",
                data={"action_type": "answer", "timed_out": "false"},
                files={"audio": ("answer.webm", webm_upload, "audio/webm")},
            )
        assert silent_resp.status_code == 200
        silent_events = _parse_sse(silent_resp.text)
        assert [ev[0] for ev in silent_events] == ["error"]
        assert silent_events[0][1]["status"] == 422
        assert "No speech was detected" in silent_events[0][1]["message"]
        # Turn 2 file must have been cleaned up and session must still have only 3 turns
        assert not (storage_provider.base_dir / f"sessions/{sid}/turn_3.webm").exists()
        async with async_session_maker() as db:
            turn_count_after_silent = len(
                (
                    await db.execute(
                        select(SessionTurn).where(SessionTurn.session_id == uuid.UUID(sid))
                    )
                )
                .scalars()
                .all()
            )
            assert turn_count_after_silent == 3

        # Unreadable sub-frame audio clip on blank Done Speaking returns clean 422 error event
        unreadable_resp = await client_a.post(
            f"/api/sessions/{sid}/turn",
            data={"action_type": "answer", "timed_out": "false"},
            files={"audio": ("answer.webm", b"not-valid-audio-header", "audio/webm")},
        )
        assert unreadable_resp.status_code == 200
        unreadable_events = _parse_sse(unreadable_resp.text)
        assert [ev[0] for ev in unreadable_events] == ["error"]
        assert unreadable_events[0][1]["status"] == 422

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

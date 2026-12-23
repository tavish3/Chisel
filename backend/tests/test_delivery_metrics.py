import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.db.models import InterviewSession, SessionReport, SessionTurn, User
from app.db.session import async_session_maker, engine
from app.graphs.post_interview.graph import run_post_interview_evaluation
from app.schemas.report import (
    AreaOfImprovement,
    OwnVoiceRewriteItem,
    OwnVoiceRewritesResult,
    PillarScore,
    QuestionGradeOutput,
    RedFlagsResult,
    RubricGradingResult,
    SynthesisResult,
    TranscriptAnnotationItem,
    TranscriptAnnotationsResult,
)
from app.services.delivery_metrics import (
    align_segment_timestamps,
    compute_turn_speaking_duration_sec,
    compute_voice_delivery_metrics,
    parse_silencedetect_output,
)
from app.services.stt_service import (
    Pass2TranscriptionResult,
    extract_word_timestamps_from_response,
    transcribe_live,
    transcribe_verbatim_with_timestamps,
)


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


def test_utf8_byte_offset_word_extraction() -> None:
    # Includes multi-byte UTF-8 em-dash '—' (3 bytes in UTF-8) before later tokens!
    text = "First — second, third."
    text_bytes = text.encode("utf-8")

    b_first_start = text_bytes.index(b"First")
    b_first_end = b_first_start + len(b"First")
    b_second_start = text_bytes.index(b"second,")
    b_second_end = b_second_start + len(b"second,")
    b_third_start = text_bytes.index(b"third.")
    b_third_end = b_third_start + len(b"third.")

    fake_resp = SimpleNamespace(
        output_text=text,
        steps=[
            SimpleNamespace(
                content=[
                    SimpleNamespace(
                        text=text,
                        annotations=[
                            SimpleNamespace(
                                type="word_info",
                                start_index=b_first_start,
                                end_index=b_first_end,
                                start_offset="0.100s",
                                end_offset="0.450s",
                                text="WRONG_FALLBACK",
                            ),
                            SimpleNamespace(
                                type="word_info",
                                start_index=b_second_start,
                                end_index=b_second_end,
                                start_offset="0.500s",
                                end_offset="0.900s",
                                text="WRONG_FALLBACK",
                            ),
                            SimpleNamespace(
                                type="word_info",
                                start_index=b_third_start,
                                end_index=b_third_end,
                                start_offset="1.000s",
                                end_offset="1.350s",
                                text="WRONG_FALLBACK",
                            ),
                        ],
                    )
                ]
            )
        ],
    )

    verbatim, timestamps = extract_word_timestamps_from_response(fake_resp)
    assert verbatim == text
    assert timestamps == [
        {"word": "First", "start_ms": 100, "end_ms": 450},
        {"word": "second,", "start_ms": 500, "end_ms": 900},
        {"word": "third.", "start_ms": 1000, "end_ms": 1350},
    ]


@pytest.mark.asyncio
async def test_stt_passes_upload_cleanup_and_config(tmp_path) -> None:
    audio_file = tmp_path / "sample.webm"
    audio_file.write_bytes(b"fake-webm")
    deleted_names: list[str] = []
    calls: list[dict] = []

    class FakeFiles:
        async def upload(self, *, file, config=None):
            assert config == {"mime_type": "audio/webm"}
            return SimpleNamespace(
                name="files/temp-123",
                uri="https://example.invalid/files/temp-123",
                mime_type="audio/webm",
            )

        async def delete(self, *, name):
            deleted_names.append(name)

    class FakeInteractions:
        async def create(self, **kwargs):
            calls.append(kwargs)
            if "custom_vocabulary" in kwargs["generation_config"]["transcription_config"]:
                return SimpleNamespace(output_text="PostgreSQL singleflight", steps=[])
            raise RuntimeError("Pass 2 boom")

    class FakeClient:
        class aio:
            files = FakeFiles()
            interactions = FakeInteractions()

    with patch("app.services.stt_service.create_genai_client", return_value=FakeClient()):
        pass1 = await transcribe_live(audio_file, custom_vocab=["PostgreSQL", "singleflight"])
        assert pass1 == "PostgreSQL singleflight"
        assert deleted_names == ["files/temp-123"]
        assert calls[0]["generation_config"]["transcription_config"]["custom_vocabulary"] == [
            "PostgreSQL",
            "singleflight",
        ]

        # Pass 2 deletes uploaded file in finally even on error, and omits custom_vocabulary
        with pytest.raises(RuntimeError, match="Pass 2 boom"):
            await transcribe_verbatim_with_timestamps(audio_file)
        assert deleted_names == ["files/temp-123", "files/temp-123"]
        pass2_tx_cfg = calls[1]["generation_config"]["transcription_config"]
        assert "custom_vocabulary" not in pass2_tx_cfg
        assert pass2_tx_cfg["mode"] == {
            "type": "verbatim",
            "timestamp_granularities": ["word"],
        }


def test_delivery_metrics_zero_guard_wpm_fillers_silences_and_rambling() -> None:
    # 1. speaking_duration_sec == 0 guard (muted mic / empty transcripts)
    empty_metrics = compute_voice_delivery_metrics(
        [
            {
                "turn_index": 1,
                "phase": "core",
                "speaker": "candidate",
                "transcript": "",
                "word_timestamps": [],
                "duration_sec": 0.0,
                "timed_out": False,
            }
        ],
        round_type="technical",
        time_limit_sec=120,
    )
    assert empty_metrics.average_wpm == 0
    assert empty_metrics.fillers_per_minute == 0.0
    assert empty_metrics.total_filler_count == 0
    assert empty_metrics.pace_assessment == "dragging"

    # 2. Speaking duration formula: (last.end_ms - first.start_ms) / 1000.0 (Decision #2)
    # 60 words spanning 30.0s (first start=1000, last end=31000) -> 120 WPM ('optimal'),
    # even though sum of individual word durations would be much smaller!
    words_60 = [
        {
            "word": f"word{i}",
            "start_ms": 1000 + i * 500,
            "end_ms": 1200 + i * 500 if i < 59 else 31000,
        }
        for i in range(60)
    ]
    assert compute_turn_speaking_duration_sec({"word_timestamps": words_60}) == 30.0

    # Sparse (<2 words) falls back to ffprobe duration_sec
    assert (
        compute_turn_speaking_duration_sec(
            {"word_timestamps": [{"word": "hi", "start_ms": 0, "end_ms": 200}], "duration_sec": 4.5}
        )
        == 4.5
    )

    # 3. Deterministic 'like'/'actually' rule + unconditional fillers + long silence (>2.5s)
    # Sentence:
    # 0: "Like" (first word -> COUNT like)
    # 1: "I"
    # 2: "like" (literal: no pause >=250ms, no punct -> DO NOT COUNT)
    # 3: "Node"
    # 4: "and"
    # 5: "actually" (literal: no pause >=250ms, no punct -> DO NOT COUNT)
    # 6: "built"
    # 7: "it,"
    # 8: "like," (adjacent comma in verbatim text -> COUNT like)
    # 9: "um" (unconditional -> COUNT um)
    # 10: "you" + 11: "know" (unconditional bigram -> COUNT you know)
    # 12: "actually" (preceded by 2700ms silence -> COUNT actually + long_silence!)
    # 13: "so" + 14: "yeah" (unconditional bigram -> COUNT so yeah)
    verbatim = "Like I like Node and actually built it, like, um you know actually so yeah"
    wt = [
        {"word": "Like", "start_ms": 0, "end_ms": 200},
        {"word": "I", "start_ms": 250, "end_ms": 350},
        {"word": "like", "start_ms": 400, "end_ms": 550},
        {"word": "Node", "start_ms": 600, "end_ms": 800},
        {"word": "and", "start_ms": 850, "end_ms": 950},
        {"word": "actually", "start_ms": 1000, "end_ms": 1200},
        {"word": "built", "start_ms": 1250, "end_ms": 1450},
        {"word": "it,", "start_ms": 1500, "end_ms": 1650},
        {"word": "like,", "start_ms": 1700, "end_ms": 1850},
        {"word": "um", "start_ms": 1900, "end_ms": 2100},
        {"word": "you", "start_ms": 2150, "end_ms": 2300},
        {"word": "know", "start_ms": 2350, "end_ms": 2500},
        {"word": "actually", "start_ms": 5200, "end_ms": 5500},
        {"word": "so", "start_ms": 5550, "end_ms": 5700},
        {"word": "yeah", "start_ms": 5750, "end_ms": 6000},
    ]

    metrics = compute_voice_delivery_metrics(
        [
            {
                "turn_index": 3,
                "phase": "core",
                "speaker": "candidate",
                "transcript": verbatim,
                "word_timestamps": wt,
                "duration_sec": 6.0,
                "timed_out": False,
            },
            # Timed turn exceeding time_limit_sec (90s) -> flagged in rambling_turn_indices
            {
                "turn_index": 5,
                "phase": "core",
                "speaker": "candidate",
                "transcript": "Long response",
                "word_timestamps": [
                    {"word": "Long", "start_ms": 0, "end_ms": 300},
                    {"word": "response", "start_ms": 92000, "end_ms": 93000},
                ],
                "duration_sec": 93.0,
                "timed_out": True,
            },
        ],
        round_type="technical",
        time_limit_sec=90,
        verbatim_texts_by_turn={3: verbatim},
    )
    assert metrics.filler_breakdown == {
        "like": 2,
        "um": 1,
        "you know": 1,
        "actually": 1,
        "so yeah": 1,
    }
    assert metrics.total_filler_count == 6
    assert metrics.long_silences == [
        {"turn_index": 3, "start_ms": 2500, "duration_ms": 2700},
        {"turn_index": 5, "start_ms": 300, "duration_ms": 91700},
    ]
    assert metrics.rambling_turn_indices == [5]


def test_fuzzy_token_sequence_alignment_and_proportional_fallback() -> None:
    # Pass 1 uses custom_vocabulary ("PostgreSQL", "FastAPI", "85ms")
    # Pass 2 splits/spells differently ("Postgres Q L", "fast api", "85 milliseconds")
    pass1_tx = "We migrated PostgreSQL and FastAPI to cut p99 latency to 85ms."
    wt = [
        {"word": "We", "start_ms": 100, "end_ms": 220},
        {"word": "migrated", "start_ms": 240, "end_ms": 600},
        {"word": "Postgres", "start_ms": 620, "end_ms": 950},
        {"word": "Q", "start_ms": 960, "end_ms": 1050},
        {"word": "L", "start_ms": 1060, "end_ms": 1150},
        {"word": "and", "start_ms": 1170, "end_ms": 1280},
        {"word": "fast", "start_ms": 1300, "end_ms": 1520},
        {"word": "api", "start_ms": 1540, "end_ms": 1800},
        {"word": "to", "start_ms": 1820, "end_ms": 1950},
        {"word": "cut", "start_ms": 1970, "end_ms": 2150},
        {"word": "p99", "start_ms": 2180, "end_ms": 2600},
        {"word": "latency", "start_ms": 2620, "end_ms": 3050},
        {"word": "to", "start_ms": 3070, "end_ms": 3180},
        {"word": "85", "start_ms": 3200, "end_ms": 3450},
        {"word": "ms.", "start_ms": 3460, "end_ms": 3800},
    ]

    start_ms, end_ms = align_segment_timestamps(
        "PostgreSQL and FastAPI to cut p99 latency to 85ms",
        wt,
        pass1_tx,
        duration_sec=4.0,
    )
    assert start_ms == 620
    assert end_ms == 3800

    # Proportional character-offset fallback when word_timestamps is empty
    fb_start, fb_end = align_segment_timestamps(
        "cut p99 latency to 85ms",
        [],
        pass1_tx,
        duration_sec=10.0,
    )
    assert fb_start is not None and fb_end is not None
    assert 5000 <= fb_start < fb_end <= 10000


@pytest.mark.asyncio
async def test_post_interview_voice_runs_pass2_only_on_core_and_aligns_segments(tmp_path) -> None:
    email = f"phase4-eval-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user = User(
            email=email,
            password_hash=hash_password("testpassword123"),
            display_name="Voice Eval Tester",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        user_id = user.id

        sess = InterviewSession(
            user_id=user_id,
            target_role="Backend Engineer",
            title="Voice Backend Round",
            status="evaluating",
            modality="voice",
            eval_mode="exam",
            round_type="technical",
            persona="friendly_peer",
            company_style="none",
            candidate_level="mid",
            target_level="mid",
            time_limit_sec=120,
            warmup_enabled=True,
            question_plan=[
                {
                    "index": 0,
                    "question": "Explain Redis caching.",
                    "competency": "Architectural Depth",
                    "target_depth": 3,
                }
            ],
            attempted_core_questions=1,
        )
        db.add(sess)
        await db.flush()
        session_id = sess.id

        # Create dummy audio files on disk via real storage_provider
        from app.core.storage import storage_provider

        sess_dir = storage_provider.resolve_path(f"sessions/{session_id}")
        sess_dir.mkdir(parents=True, exist_ok=True)
        for idx in (1, 3, 5):
            (sess_dir / f"turn_{idx}.webm").write_bytes(b"fake-webm")

        db.add_all(
            [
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
                    transcript="Warmup should never run Pass 2 STT.",
                    audio_path=f"sessions/{session_id}/turn_1.webm",
                    duration_sec=5.0,
                ),
                SessionTurn(
                    session_id=session_id,
                    turn_index=2,
                    phase="core",
                    question_index=0,
                    speaker="interviewer",
                    action_type="question",
                    transcript="Explain Redis caching.",
                ),
                SessionTurn(
                    session_id=session_id,
                    turn_index=3,
                    phase="core",
                    question_index=0,
                    speaker="candidate",
                    action_type="answer",
                    transcript="We used Redis Cluster and cut latency to 40ms.",
                    audio_path=f"sessions/{session_id}/turn_3.webm",
                    duration_sec=4.0,
                ),
                SessionTurn(
                    session_id=session_id,
                    turn_index=4,
                    phase="closing",
                    question_index=-1,
                    speaker="interviewer",
                    action_type="question",
                    transcript="Any questions for us?",
                ),
                SessionTurn(
                    session_id=session_id,
                    turn_index=5,
                    phase="closing",
                    question_index=-1,
                    speaker="candidate",
                    action_type="answer",
                    transcript="Closing should not enter delivery metrics.",
                    audio_path=f"sessions/{session_id}/turn_5.webm",
                    duration_sec=3.0,
                ),
            ]
        )
        await db.commit()

    pass2_called_paths: list[str] = []

    async def fake_pass2(audio_path):
        pass2_called_paths.append(str(audio_path))
        return Pass2TranscriptionResult(
            verbatim_text="We used Redis Cluster and cut latency to 40ms.",
            word_timestamps=[
                {"word": "We", "start_ms": 100, "end_ms": 250},
                {"word": "used", "start_ms": 280, "end_ms": 480},
                {"word": "Redis", "start_ms": 500, "end_ms": 800},
                {"word": "Cluster", "start_ms": 820, "end_ms": 1200},
                {"word": "and", "start_ms": 1220, "end_ms": 1350},
                {"word": "cut", "start_ms": 1380, "end_ms": 1600},
                {"word": "latency", "start_ms": 1620, "end_ms": 2000},
                {"word": "to", "start_ms": 2020, "end_ms": 2150},
                {"word": "40ms.", "start_ms": 2180, "end_ms": 2600},
            ],
        )

    async def fake_llm(_msgs, *, thinking_level=None, structured_schema=None, **_kw):
        if structured_schema is RubricGradingResult:
            return RubricGradingResult(
                rubric_scores=[
                    PillarScore(pillar="Technical Accuracy", score=8.0, rationale="Good."),
                    PillarScore(pillar="Architectural Depth", score=8.0, rationale="Good."),
                    PillarScore(pillar="Trade-off Analysis", score=8.0, rationale="Good."),
                    PillarScore(pillar="Edge Cases & Reliability", score=8.0, rationale="Good."),
                    PillarScore(pillar="Communication Clarity", score=8.0, rationale="Good."),
                ],
                question_grades=[
                    QuestionGradeOutput(
                        question_index=0,
                        question_text="Explain Redis caching.",
                        score=8.0,
                        evidence_quote="Redis Cluster and cut latency to 40ms",
                        whats_good="Cited concrete latency reduction.",
                        whats_missing="Eviction strategy.",
                        how_to_improve="Mention LFU vs LRU.",
                    )
                ],
            )
        if structured_schema is OwnVoiceRewritesResult:
            return OwnVoiceRewritesResult(
                rewrites=[
                    OwnVoiceRewriteItem(question_index=0, own_voice_rewrite="Tighter answer.")
                ]
            )
        if structured_schema is TranscriptAnnotationsResult:
            return TranscriptAnnotationsResult(
                segments=[
                    TranscriptAnnotationItem(
                        turn_index=3,
                        text="cut latency to 40ms",
                        label="strong",
                        tooltip_note="Concrete outcome.",
                    )
                ]
            )
        if structured_schema is RedFlagsResult:
            return RedFlagsResult(red_flags=[])
        if structured_schema is SynthesisResult:
            return SynthesisResult(
                areas_of_improvement=[
                    AreaOfImprovement(
                        area="Eviction Policies",
                        priority="medium",
                        actionable_tip="Detail eviction trade-offs.",
                    )
                ],
                new_checklist_items=[],
            )
        raise AssertionError(f"Unexpected schema {structured_schema}")

    try:
        with (
            patch(
                "app.graphs.post_interview.nodes.transcribe_verbatim_with_timestamps",
                side_effect=fake_pass2,
            ),
            patch(
                "app.graphs.post_interview.nodes.ainvoke_with_retry",
                side_effect=fake_llm,
            ),
        ):
            await run_post_interview_evaluation(session_id, ended_early=False)

        # Only turn_3.webm (phase == 'core') was passed to Pass 2 STT!
        assert len(pass2_called_paths) == 1
        assert pass2_called_paths[0].endswith("turn_3.webm")

        async with async_session_maker() as db:
            turn3 = (
                await db.execute(
                    select(SessionTurn).where(
                        SessionTurn.session_id == session_id,
                        SessionTurn.turn_index == 3,
                    )
                )
            ).scalar_one()
            assert turn3.word_timestamps is not None
            assert len(turn3.word_timestamps) == 9

            turn1 = (
                await db.execute(
                    select(SessionTurn).where(
                        SessionTurn.session_id == session_id,
                        SessionTurn.turn_index == 1,
                    )
                )
            ).scalar_one()
            assert turn1.word_timestamps is None

            report = (
                await db.execute(
                    select(SessionReport).where(SessionReport.session_id == session_id)
                )
            ).scalar_one()
            assert report.voice_delivery_metrics is not None
            assert report.voice_delivery_metrics["average_wpm"] > 0
            assert len(report.annotated_transcript) == 1
            seg = report.annotated_transcript[0]
            assert seg["start_ms"] == 1380
            assert seg["end_ms"] == 2600
    finally:
        from app.core.storage import storage_provider

        storage_provider.delete_session_dir(session_id)
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()


def test_acoustic_silence_parsing_absorbed_gaps_and_summary_copy() -> None:
    stderr = "\n".join(
        [
            "[silencedetect @ 0x1] silence_start: 0.00",
            "[silencedetect @ 0x1] silence_end: 0.65 | silence_duration: 0.65",
            "[silencedetect @ 0x1] silence_start: 1.40",
            "[silencedetect @ 0x1] silence_end: 4.40 | silence_duration: 3.00",
            "[silencedetect @ 0x1] silence_start: 5.10",
            "[silencedetect @ 0x1] silence_end: 5.55 | silence_duration: 0.45",
            "[silencedetect @ 0x1] silence_start: 6.20",
            "[silencedetect @ 0x1] silence_end: 9.80 | silence_duration: 3.60",
            "[silencedetect @ 0x1] silence_start: 10.00",
        ]
    )
    parsed = parse_silencedetect_output(stderr, duration_sec=9.82)
    # Leading (0.00..0.65), trailing near EOF (6.20..9.80), and unclosed (10.00) must be dropped.
    assert parsed == [
        {"start_ms": 1400, "end_ms": 4400, "duration_ms": 3000},
        {"start_ms": 5100, "end_ms": 5550, "duration_ms": 450},
    ]

    # Simulate gemini-transcribe-1 absorbing silences into preceding/following word spans:
    # - 3.0s silence [1400..4400] absorbed at end of "answer" [880..4800] -> before "like"
    # - 0.45s silence [5100..5550] absorbed at start of "actually" [5100..5900] -> before "actually"
    wt = [
        {"word": "First", "start_ms": 650, "end_ms": 880},
        {"word": "answer", "start_ms": 880, "end_ms": 4800},
        {"word": "like", "start_ms": 4800, "end_ms": 5100},
        {"word": "actually", "start_ms": 5100, "end_ms": 5900},
        {"word": "done", "start_ms": 5900, "end_ms": 6200},
    ]
    metrics = compute_voice_delivery_metrics(
        [
            {
                "turn_index": 1,
                "phase": "core",
                "speaker": "candidate",
                "transcript": "First answer like actually done",
                "word_timestamps": wt,
                "duration_sec": 9.82,
                "timed_out": False,
            }
        ],
        round_type="technical",
        time_limit_sec=120,
        acoustic_silences_by_turn={1: parsed},
    )
    assert metrics.long_silences == [{"turn_index": 1, "start_ms": 1400, "duration_ms": 3000}]
    assert metrics.filler_breakdown == {"like": 1, "actually": 1}
    assert metrics.total_filler_count == 2
    assert "((" not in metrics.summary and "))" not in metrics.summary

    # Verify summary has no nested parentheses for optimal / rushing / dragging WPM bands
    for word_count, expected_pace in ((20, "dragging"), (30, "optimal"), (45, "rushing")):
        words = [
            {
                "word": f"w{i}",
                "start_ms": i * (15000 // word_count),
                "end_ms": (i + 1) * (15000 // word_count),
            }
            for i in range(word_count)
        ]
        m = compute_voice_delivery_metrics(
            [
                {
                    "turn_index": 1,
                    "phase": "core",
                    "speaker": "candidate",
                    "transcript": " ".join(w["word"] for w in words),
                    "word_timestamps": words,
                    "duration_sec": 15.0,
                    "timed_out": False,
                }
            ],
            round_type="technical",
            time_limit_sec=120,
        )
        assert m.pace_assessment == expected_pace
        # No nested parentheses inside summary
        depth = 0
        for ch in m.summary:
            if ch == "(":
                depth += 1
                assert depth <= 1, f"Nested parentheses in summary: {m.summary}"
            elif ch == ")":
                depth -= 1

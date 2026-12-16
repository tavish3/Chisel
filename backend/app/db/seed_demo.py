import asyncio
import io
import math
import struct
import uuid
import wave
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.core.storage import _probe_media_info, storage_provider
from app.db.models import (
    InterviewSession,
    SessionReport,
    SessionTurn,
    StoryBankEntry,
    StudyChecklistItem,
    User,
)
from app.db.session import async_session_maker, engine
from app.graphs.post_interview.nodes import compute_letter_grade, compute_overall_score
from app.schemas.report import AnnotatedSegment, RetakeComparison
from app.services.delivery_metrics import align_segment_timestamps, compute_voice_delivery_metrics

DEMO_EMAIL = "demo@studio.local"
DEMO_PASSWORD = "demo1234"
DEMO_DISPLAY_NAME = "Demo Studio"

_DEMO_NAMESPACE = uuid.UUID("7b3c9b10-5c11-4f42-9b10-3c8a5e7d0000")

SESSION_ID_TECH_VOICE_PARENT = uuid.uuid5(_DEMO_NAMESPACE, "session:tech-voice-parent")
SESSION_ID_TECH_VOICE_POLISH = uuid.uuid5(_DEMO_NAMESPACE, "session:tech-voice-polish")
SESSION_ID_BEHAVIORAL_EXAM = uuid.uuid5(_DEMO_NAMESPACE, "session:behavioral-exam")
SESSION_ID_CASE_COACH = uuid.uuid5(_DEMO_NAMESPACE, "session:case-coach")


def _demo_turn_id(session_slug: str, turn_index: int) -> uuid.UUID:
    return uuid.uuid5(_DEMO_NAMESPACE, f"turn:{session_slug}:{turn_index}")


def _demo_story_id(slug: str) -> uuid.UUID:
    return uuid.uuid5(_DEMO_NAMESPACE, f"story:{slug}")


def _demo_checklist_id(slug: str) -> uuid.UUID:
    return uuid.uuid5(_DEMO_NAMESPACE, f"checklist:{slug}")


def _make_studio_wav_bytes(duration_sec: float, frequency_hz: float = 220.0) -> bytes:
    """Create a valid mono 16-bit PCM WAV buffer with a gentle modulated waveform."""
    sample_rate = 8000
    num_samples = max(800, int(duration_sec * sample_rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        samples = bytearray()
        for i in range(num_samples):
            t = i / sample_rate
            envelope = 0.25 + 0.70 * abs(math.sin(2.0 * math.pi * 1.4 * t))
            val = int(7500 * envelope * math.sin(2.0 * math.pi * frequency_hz * t))
            samples.extend(struct.pack("<h", val))
        wf.writeframes(bytes(samples))
    return buf.getvalue()


def _build_word_timestamps(
    transcript: str,
    *,
    start_ms: int = 250,
    word_ms: int = 250,
    gap_ms: int = 75,
    pause_before_word_idx: int | None = None,
    pause_ms: int = 2750,
) -> list[dict[str, Any]]:
    """Build deterministic Pass 2 word timestamps aligned to the transcript tokens."""
    cursor = start_ms
    result: list[dict[str, Any]] = []
    for idx, word in enumerate(transcript.split()):
        if idx > 0:
            cursor += pause_ms if pause_before_word_idx == idx else gap_ms
        end = cursor + word_ms
        result.append({"word": word, "start_ms": cursor, "end_ms": end})
        cursor = end
    return result


async def _ensure_demo_turn_audio(
    session_id: uuid.UUID,
    turn_index: int,
    target_duration_sec: float,
    *,
    frequency_hz: float = 220.0,
) -> tuple[str, float]:
    """Ensure a valid disk-remuxed .webm clip exists for a demo voice turn."""
    rel_path = f"sessions/{session_id}/turn_{turn_index}.webm"
    abs_path = storage_provider.resolve_path(rel_path)
    if abs_path.is_file() and abs_path.stat().st_size > 0:
        fmt, codecs, duration = await _probe_media_info(abs_path)
        if "webm" in fmt and "opus" in codecs and duration > 0.5:
            return rel_path, round(duration, 3)

    wav_bytes = _make_studio_wav_bytes(target_duration_sec, frequency_hz=frequency_hz)
    return await storage_provider.save_turn_audio(
        session_id,
        turn_index,
        wav_bytes,
        filename=f"demo_turn_{turn_index}.wav",
    )


async def ensure_demo_user(db: AsyncSession) -> User:
    """Create the demo user idempotently if it does not already exist."""
    result = await db.execute(select(User).where(User.email == DEMO_EMAIL))
    existing = result.scalar_one_or_none()
    if existing is not None:
        return existing

    demo_user = User(
        email=DEMO_EMAIL,
        password_hash=hash_password(DEMO_PASSWORD),
        display_name=DEMO_DISPLAY_NAME,
        is_demo=True,
    )
    db.add(demo_user)
    await db.commit()
    await db.refresh(demo_user)
    return demo_user


def _build_aligned_segments(
    raw_specs: list[dict[str, Any]],
    turns_by_index: dict[int, dict[str, Any]],
    *,
    is_voice: bool,
) -> list[dict[str, Any]]:
    aligned: list[dict[str, Any]] = []
    for spec in raw_specs:
        turn_idx = int(spec["turn_index"])
        turn = turns_by_index[turn_idx]
        tx = str(turn["transcript"])
        seg_text = str(spec["text"])
        if seg_text not in tx:
            raise ValueError(f"Demo segment '{seg_text}' is not a substring of turn {turn_idx}")
        start_ms: int | None = None
        end_ms: int | None = None
        if is_voice:
            start_ms, end_ms = align_segment_timestamps(
                seg_text,
                turn.get("word_timestamps"),
                tx,
                turn.get("duration_sec"),
            )
        aligned.append(
            AnnotatedSegment(
                turn_index=turn_idx,
                text=seg_text,
                start_ms=start_ms,
                end_ms=end_ms,
                label=spec["label"],
                tooltip_note=spec.get("tooltip_note"),
            ).model_dump()
        )
    return aligned


async def _seed_session_if_missing(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    session_kwargs: dict[str, Any],
    turns_data: list[dict[str, Any]],
    report_kwargs: dict[str, Any],
) -> None:
    """Insert a demo session, its turns, and its report idempotently."""
    existing = (
        await db.execute(select(InterviewSession).where(InterviewSession.id == session_id))
    ).scalar_one_or_none()
    if existing is not None:
        return

    sess = InterviewSession(id=session_id, **session_kwargs)
    db.add(sess)
    await db.flush()

    for turn in turns_data:
        db.add(SessionTurn(session_id=session_id, **turn))

    db.add(SessionReport(session_id=session_id, **report_kwargs))


async def _seed_voice_pair(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> None:
    tech_question_plan = [
        {
            "index": 0,
            "question": (
                "Walk me through how you diagnose and resolve an event-loop latency spike "
                "in a production Node.js API server."
            ),
            "competency": "Technical Accuracy",
            "target_depth": 3,
        },
        {
            "index": 1,
            "question": (
                "How do you design a Redis read-through cache for high-traffic endpoints "
                "without triggering cache stampedes?"
            ),
            "competency": "Architectural Depth",
            "target_depth": 4,
        },
        {
            "index": 2,
            "question": (
                "When PostgreSQL queries degrade under burst traffic, how do you isolate "
                "lock contention and safely roll out missing indexes?"
            ),
            "competency": "Edge Cases & Reliability",
            "target_depth": 4,
        },
    ]

    # --- Session 1: Voice Mode Parent (Exam, Technical) ---
    p_t1_tx = (
        "I have four years building Node.js and PostgreSQL services for our payments platform, "
        "focused on API reliability and latency."
    )
    p_t3_tx = (
        "Um so when our Node.js API hit an event-loop spike, I basically checked CPU "
        "flamegraphs and, like, found synchronous JSON parsing blocking requests. Uh we moved "
        "parsing to worker threads actually cutting p99 latency, you know, down significantly."
    )
    p_t5_tx = (
        "For Redis caching, we used cache-aside with TTL jitter and sort of relied on "
        "singleflight coalescing so, like, simultaneous misses wouldn't overload Postgres "
        "during flash traffic spikes."
    )
    p_t7_tx = (
        "When Postgres deadlocks happen under load, we inspect pg_stat_activity and "
        "basically add indexes concurrently while retrying transient serialization errors "
        "with jittered backoff."
    )
    p_t9_tx = "How does your platform team run Redis failover drills in production?"

    # Fast rushing pace (>165 WPM) + 2750ms long silence before "actually" in Turn 3
    p_t3_wt = _build_word_timestamps(
        p_t3_tx,
        start_ms=250,
        word_ms=200,
        gap_ms=55,
        pause_before_word_idx=23,  # before "actually"
        pause_ms=2750,
    )
    p_t5_wt = _build_word_timestamps(p_t5_tx, start_ms=250, word_ms=240, gap_ms=65)
    p_t7_wt = _build_word_timestamps(p_t7_tx, start_ms=250, word_ms=245, gap_ms=65)

    p_audio_1, p_dur_1 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_PARENT, 1, 5.2, frequency_hz=196.0
    )
    p_audio_3, p_dur_3 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_PARENT,
        3,
        round((p_t3_wt[-1]["end_ms"] / 1000.0) + 1.2, 2),
        frequency_hz=220.0,
    )
    p_audio_5, p_dur_5 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_PARENT,
        5,
        round((p_t5_wt[-1]["end_ms"] / 1000.0) + 1.2, 2),
        frequency_hz=246.9,
    )
    p_audio_7, p_dur_7 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_PARENT,
        7,
        round((p_t7_wt[-1]["end_ms"] / 1000.0) + 1.2, 2),
        frequency_hz=261.6,
    )
    p_audio_9, p_dur_9 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_PARENT, 9, 4.5, frequency_hz=233.1
    )

    p_created = now - timedelta(days=10)
    p_turns_data: list[dict[str, Any]] = [
        {
            "id": _demo_turn_id("tech-voice-parent", 0),
            "turn_index": 0,
            "phase": "warmup",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "Welcome. Before we dive into the core Backend Engineer questions, walk me "
                "through your recent backend experience and what drew you to this role."
            ),
            "created_at": p_created + timedelta(seconds=10),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 1),
            "turn_index": 1,
            "phase": "warmup",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": p_t1_tx,
            "audio_path": p_audio_1,
            "duration_sec": p_dur_1,
            "created_at": p_created + timedelta(seconds=45),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 2),
            "turn_index": 2,
            "phase": "core",
            "question_index": 0,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": tech_question_plan[0]["question"],
            "created_at": p_created + timedelta(minutes=1),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 3),
            "turn_index": 3,
            "phase": "core",
            "question_index": 0,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": p_t3_tx,
            "word_timestamps": p_t3_wt,
            "audio_path": p_audio_3,
            "duration_sec": p_dur_3,
            "created_at": p_created + timedelta(minutes=2),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 4),
            "turn_index": 4,
            "phase": "core",
            "question_index": 1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": tech_question_plan[1]["question"],
            "created_at": p_created + timedelta(minutes=3),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 5),
            "turn_index": 5,
            "phase": "core",
            "question_index": 1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": p_t5_tx,
            "word_timestamps": p_t5_wt,
            "audio_path": p_audio_5,
            "duration_sec": p_dur_5,
            "created_at": p_created + timedelta(minutes=4),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 6),
            "turn_index": 6,
            "phase": "core",
            "question_index": 2,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": tech_question_plan[2]["question"],
            "created_at": p_created + timedelta(minutes=5),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 7),
            "turn_index": 7,
            "phase": "core",
            "question_index": 2,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": p_t7_tx,
            "word_timestamps": p_t7_wt,
            "audio_path": p_audio_7,
            "duration_sec": p_dur_7,
            "created_at": p_created + timedelta(minutes=6),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 8),
            "turn_index": 8,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "That wraps up my core technical questions. What questions do you have "
                "for me about the team or infrastructure?"
            ),
            "created_at": p_created + timedelta(minutes=7),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 9),
            "turn_index": 9,
            "phase": "closing",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": p_t9_tx,
            "audio_path": p_audio_9,
            "duration_sec": p_dur_9,
            "created_at": p_created + timedelta(minutes=8),
        },
        {
            "id": _demo_turn_id("tech-voice-parent", 10),
            "turn_index": 10,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "We run quarterly GameDay failover exercises in staging and production canary "
                "shards. Thanks for your time today!"
            ),
            "created_at": p_created + timedelta(minutes=9),
        },
    ]

    p_core_cand = [t for t in p_turns_data if t["phase"] == "core" and t["speaker"] == "candidate"]
    p_vdm = compute_voice_delivery_metrics(
        p_core_cand,
        round_type="technical",
        time_limit_sec=120,
        verbatim_texts_by_turn={
            3: p_t3_tx,
            5: p_t5_tx,
            7: p_t7_tx,
        },
    ).model_dump()

    p_rubric = [
        {
            "pillar": "Technical Accuracy",
            "score": 7.5,
            "rationale": "Correctly identified CPU flamegraphs, singleflight, and CONCURRENTLY.",
        },
        {
            "pillar": "Architectural Depth",
            "score": 7.0,
            "rationale": "Solid pattern choices, but missed worker-pool backpressure and bounds.",
        },
        {
            "pillar": "Trade-off Analysis",
            "score": 7.0,
            "rationale": "Mentioned TTL jitter without quantifying stale-read tolerance.",
        },
        {
            "pillar": "Edge Cases & Reliability",
            "score": 7.5,
            "rationale": "Covered serialization retries, though lock ordering was omitted.",
        },
        {
            "pillar": "Communication Clarity",
            "score": 7.0,
            "rationale": (
                "Rushed pacing and frequent filler phrases reduced senior executive clarity."
            ),
        },
    ]
    p_overall = compute_overall_score(p_rubric)
    p_grade = compute_letter_grade(p_overall)

    p_turns_by_idx = {int(t["turn_index"]): t for t in p_turns_data}
    p_annotated = _build_aligned_segments(
        [
            {
                "turn_index": 3,
                "text": "checked CPU flamegraphs",
                "label": "strong",
                "tooltip_note": "Good first-principles diagnostic starting point.",
            },
            {
                "turn_index": 3,
                "text": "down significantly",
                "label": "vague",
                "tooltip_note": "Quantify exact before/after p99 latency in milliseconds.",
            },
            {
                "turn_index": 5,
                "text": "singleflight coalescing",
                "label": "strong",
                "tooltip_note": "Effective stampede mitigation mechanism.",
            },
            {
                "turn_index": 7,
                "text": "retrying transient serialization errors with jittered backoff",
                "label": "strong",
                "tooltip_note": "Good mention of bounded retry jitter.",
            },
        ],
        p_turns_by_idx,
        is_voice=True,
    )

    p_areas = [
        {
            "area": "Quantify Production Impact",
            "priority": "high",
            "actionable_tip": (
                "State concrete before/after p99 latency and QPS numbers instead of "
                "'significantly'."
            ),
        },
        {
            "area": "Vocal Pacing & Filler Control",
            "priority": "medium",
            "actionable_tip": (
                "Slow toward 130–150 WPM and pause silently instead of using 'um' or 'basically'."
            ),
        },
    ]

    await _seed_session_if_missing(
        db,
        session_id=SESSION_ID_TECH_VOICE_PARENT,
        session_kwargs={
            "user_id": user_id,
            "parent_session_id": None,
            "retake_type": None,
            "preset_id": "nodejs-backend",
            "target_role": "Backend Engineer",
            "title": "Backend Engineer — Technical",
            "status": "completed",
            "modality": "voice",
            "eval_mode": "exam",
            "round_type": "technical",
            "persona": "skeptical_hiring_manager",
            "company_style": "none",
            "candidate_level": "mid",
            "target_level": "senior",
            "adaptive_difficulty": False,
            "length_preset": "sprint_10m",
            "time_limit_sec": 120,
            "think_time_sec": 6,
            "warmup_enabled": True,
            "topic": "Node.js, REST & async APIs, PostgreSQL, caching, queues, and reliability",
            "context_brief": {
                "matched_skills": ["Node.js", "Redis", "PostgreSQL"],
                "missing_jd_skills": ["Worker thread backpressure"],
                "claimed_projects_to_probe": ["Payments API latency optimization"],
                "stretch_gap_summary": "Demonstrate senior-level metric rigor and lock ordering.",
                "custom_vocab": ["Node.js", "PostgreSQL", "singleflight", "pg_stat_activity"],
            },
            "question_plan": tech_question_plan,
            "attempted_core_questions": 3,
            "hints_used_count": 0,
            "overall_score": p_overall,
            "letter_grade": p_grade,
            "created_at": p_created,
            "evaluating_started_at": p_created + timedelta(minutes=9, seconds=30),
            "completed_at": p_created + timedelta(minutes=10),
        },
        turns_data=p_turns_data,
        report_kwargs={
            "id": uuid.uuid5(_DEMO_NAMESPACE, "report:tech-voice-parent"),
            "rubric_scores": p_rubric,
            "question_evaluations": [
                {
                    "question_index": 0,
                    "question_text": tech_question_plan[0]["question"],
                    "score": 6.8,
                    "evidence_quote": (
                        "moved parsing to worker threads actually cutting p99 latency, "
                        "you know, down significantly"
                    ),
                    "whats_good": (
                        "Identified CPU flamegraphs and offloaded synchronous JSON parsing."
                    ),
                    "whats_missing": (
                        "Missing baseline vs post-fix p99 metrics and worker queue bounds."
                    ),
                    "how_to_improve": (
                        "Quote exact latency percentiles and explain worker pool limits."
                    ),
                    "confidence": "high",
                    "confidence_reason": (
                        "Clear diagnostic sequence despite vague outcome phrasing."
                    ),
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "When our Node.js payments API spiked past 650ms p99, I captured V8 CPU "
                        "flamegraphs and isolated synchronous JSON parsing blocking the loop. "
                        "Moving validation onto a bounded worker pool cut p99 latency under 100ms."
                    ),
                },
                {
                    "question_index": 1,
                    "question_text": tech_question_plan[1]["question"],
                    "score": 7.4,
                    "evidence_quote": (
                        "used cache-aside with TTL jitter and sort of relied on "
                        "singleflight coalescing"
                    ),
                    "whats_good": "Combined TTL jitter with singleflight stampede protection.",
                    "whats_missing": (
                        "Did not specify stale-while-revalidate window or fallback behavior."
                    ),
                    "how_to_improve": "Quantify read QPS reduction and Redis failover bounds.",
                    "confidence": "high",
                    "confidence_reason": "Direct architectural description.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "We paired cache-aside with singleflight request coalescing and 15% TTL "
                        "jitter, cutting Postgres primary read load by over 70% during bursts."
                    ),
                },
                {
                    "question_index": 2,
                    "question_text": tech_question_plan[2]["question"],
                    "score": 7.4,
                    "evidence_quote": (
                        "inspect pg_stat_activity and basically add indexes concurrently while "
                        "retrying transient serialization errors with jittered backoff"
                    ),
                    "whats_good": "Used CONCURRENTLY for safe index builds and jittered retries.",
                    "whats_missing": "Omitted pg_locks inspection and canonical lock ordering.",
                    "how_to_improve": (
                        "Explain how deterministic row-lock ordering prevents 40P01 cycles."
                    ),
                    "confidence": "high",
                    "confidence_reason": "Practical Postgres operational knowledge.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "I inspect pg_stat_activity and pg_locks first, enforce canonical row-lock "
                        "ordering to stop deadlocks at the root, and roll out partial indexes with "
                        "CREATE INDEX CONCURRENTLY."
                    ),
                },
            ],
            "annotated_transcript": p_annotated,
            "red_flags": [
                {
                    "category": "missing_metrics",
                    "severity": "warning",
                    "evidence_quote": "cutting p99 latency, you know, down significantly",
                    "explanation": "Claims latency dropped significantly without numeric metrics.",
                }
            ],
            "areas_of_improvement": p_areas,
            "voice_delivery_metrics": p_vdm,
            "closing_questions_grade": {
                "score": 7.5,
                "feedback": "Relevant operational question on Redis failover drills.",
            },
            "retake_comparison": None,
        },
    )

    # --- Session 2: Voice Mode Polish Retake (Exam, Technical) ---
    r_t1_tx = (
        "I have four years building high-throughput Node.js and PostgreSQL services for "
        "payments checkout, focusing on p99 latency and zero-downtime reliability."
    )
    r_t3_tx = (
        "When our Node.js checkout API spiked to 680ms p99, I captured V8 CPU profiles and "
        "isolated synchronous payload validation blocking the event loop. Offloading validation "
        "and bounding worker queues cut p99 latency down to 95ms."
    )
    r_t5_tx = (
        "To prevent Redis cache stampedes, we combined request singleflight coalescing with "
        "randomized 15-percent TTL jitter and stale-while-revalidate serving, reducing Postgres "
        "primary read QPS by 74 percent during peak drops."
    )
    r_t7_tx = (
        "Um we diagnose lock contention via pg_stat_activity and pg_locks, enforce canonical "
        "row lock ordering, deploy partial indexes with CREATE INDEX CONCURRENTLY, and bound "
        "40P01 retries with exponential jitter."
    )
    r_t9_tx = (
        "How do you set p99 latency error budgets between product teams and platform infra?"
    )

    # Optimal conversational pace (~135-145 WPM), 0 long silences, 1 filler total
    r_t3_wt = _build_word_timestamps(r_t3_tx, start_ms=250, word_ms=340, gap_ms=85)
    r_t5_wt = _build_word_timestamps(r_t5_tx, start_ms=250, word_ms=350, gap_ms=85)
    r_t7_wt = _build_word_timestamps(r_t7_tx, start_ms=250, word_ms=355, gap_ms=90)

    r_audio_1, r_dur_1 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_POLISH, 1, 5.2, frequency_hz=196.0
    )
    r_audio_3, r_dur_3 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_POLISH,
        3,
        round((r_t3_wt[-1]["end_ms"] / 1000.0) + 1.2, 2),
        frequency_hz=220.0,
    )
    r_audio_5, r_dur_5 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_POLISH,
        5,
        round((r_t5_wt[-1]["end_ms"] / 1000.0) + 1.2, 2),
        frequency_hz=246.9,
    )
    r_audio_7, r_dur_7 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_POLISH,
        7,
        round((r_t7_wt[-1]["end_ms"] / 1000.0) + 1.2, 2),
        frequency_hz=261.6,
    )
    r_audio_9, r_dur_9 = await _ensure_demo_turn_audio(
        SESSION_ID_TECH_VOICE_POLISH, 9, 4.5, frequency_hz=233.1
    )

    r_created = now - timedelta(days=1)
    r_turns_data: list[dict[str, Any]] = [
        {
            "id": _demo_turn_id("tech-voice-polish", 0),
            "turn_index": 0,
            "phase": "warmup",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "Welcome back. Before we revisit the core Backend Engineer questions, give me a "
                "concise summary of your recent backend work."
            ),
            "created_at": r_created + timedelta(seconds=10),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 1),
            "turn_index": 1,
            "phase": "warmup",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": r_t1_tx,
            "audio_path": r_audio_1,
            "duration_sec": r_dur_1,
            "created_at": r_created + timedelta(seconds=45),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 2),
            "turn_index": 2,
            "phase": "core",
            "question_index": 0,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": tech_question_plan[0]["question"],
            "created_at": r_created + timedelta(minutes=1),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 3),
            "turn_index": 3,
            "phase": "core",
            "question_index": 0,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": r_t3_tx,
            "word_timestamps": r_t3_wt,
            "audio_path": r_audio_3,
            "duration_sec": r_dur_3,
            "created_at": r_created + timedelta(minutes=2),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 4),
            "turn_index": 4,
            "phase": "core",
            "question_index": 1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": tech_question_plan[1]["question"],
            "created_at": r_created + timedelta(minutes=3),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 5),
            "turn_index": 5,
            "phase": "core",
            "question_index": 1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": r_t5_tx,
            "word_timestamps": r_t5_wt,
            "audio_path": r_audio_5,
            "duration_sec": r_dur_5,
            "created_at": r_created + timedelta(minutes=4),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 6),
            "turn_index": 6,
            "phase": "core",
            "question_index": 2,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": tech_question_plan[2]["question"],
            "created_at": r_created + timedelta(minutes=5),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 7),
            "turn_index": 7,
            "phase": "core",
            "question_index": 2,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": r_t7_tx,
            "word_timestamps": r_t7_wt,
            "audio_path": r_audio_7,
            "duration_sec": r_dur_7,
            "created_at": r_created + timedelta(minutes=6),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 8),
            "turn_index": 8,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": "That finishes the core round. Any questions for us?",
            "created_at": r_created + timedelta(minutes=7),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 9),
            "turn_index": 9,
            "phase": "closing",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": r_t9_tx,
            "audio_path": r_audio_9,
            "duration_sec": r_dur_9,
            "created_at": r_created + timedelta(minutes=8),
        },
        {
            "id": _demo_turn_id("tech-voice-polish", 10),
            "turn_index": 10,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "We set quarterly SLO error budgets jointly with product engineering and gate "
                "high-risk releases when burn exceeds 2x. Great talking with you!"
            ),
            "created_at": r_created + timedelta(minutes=9),
        },
    ]

    r_core_cand = [t for t in r_turns_data if t["phase"] == "core" and t["speaker"] == "candidate"]
    r_vdm = compute_voice_delivery_metrics(
        r_core_cand,
        round_type="technical",
        time_limit_sec=120,
        verbatim_texts_by_turn={
            3: r_t3_tx,
            5: r_t5_tx,
            7: r_t7_tx,
        },
    ).model_dump()

    r_rubric = [
        {
            "pillar": "Technical Accuracy",
            "score": 9.0,
            "rationale": "Crisp diagnostics with V8 profiling, pg_locks, and 40P01 ordering.",
        },
        {
            "pillar": "Architectural Depth",
            "score": 9.0,
            "rationale": (
                "Integrated bounded worker queues and singleflight + stale-while-revalidate."
            ),
        },
        {
            "pillar": "Trade-off Analysis",
            "score": 8.5,
            "rationale": "Clear read-load vs freshness trade-offs with 15% TTL jitter.",
        },
        {
            "pillar": "Edge Cases & Reliability",
            "score": 9.0,
            "rationale": "Covered canonical row lock ordering and CONCURRENTLY rollout safety.",
        },
        {
            "pillar": "Communication Clarity",
            "score": 8.5,
            "rationale": "Measured optimal pace with minimal fillers and quantified outcomes.",
        },
    ]
    r_overall = compute_overall_score(r_rubric)
    r_grade = compute_letter_grade(r_overall)

    r_turns_by_idx = {int(t["turn_index"]): t for t in r_turns_data}
    r_annotated = _build_aligned_segments(
        [
            {
                "turn_index": 3,
                "text": "spiked to 680ms p99, I captured V8 CPU profiles",
                "label": "strong",
                "tooltip_note": "Strong baseline metric paired with targeted profiling.",
            },
            {
                "turn_index": 3,
                "text": "cut p99 latency down to 95ms",
                "label": "strong",
                "tooltip_note": "Quantified production outcome.",
            },
            {
                "turn_index": 5,
                "text": "reducing Postgres primary read QPS by 74 percent",
                "label": "strong",
                "tooltip_note": "Concrete database load reduction impact.",
            },
            {
                "turn_index": 7,
                "text": "enforce canonical row lock ordering",
                "label": "strong",
                "tooltip_note": "Direct root-cause deadlock prevention.",
            },
        ],
        r_turns_by_idx,
        is_voice=True,
    )

    p_by_pillar = {p["pillar"]: float(p["score"]) for p in p_rubric}
    pillar_deltas = {
        p["pillar"]: round(float(p["score"]) - p_by_pillar[p["pillar"]], 1) for p in r_rubric
    }
    retake_comp = RetakeComparison(
        parent_session_id=str(SESSION_ID_TECH_VOICE_PARENT),
        retake_type="polish",
        score_delta=r_overall - p_overall,
        pillar_deltas=pillar_deltas,
        improvements_verified=[
            (
                f"Cut filler rate from {p_vdm['fillers_per_minute']:.1f}/min "
                f"({p_vdm['total_filler_count']} fillers) down to "
                f"{r_vdm['fillers_per_minute']:.1f}/min ({r_vdm['total_filler_count']} filler) "
                f"and slowed from {p_vdm['average_wpm']} WPM to {r_vdm['average_wpm']} WPM."
            ),
            (
                "Replaced vague claims with quantified production metrics "
                "(680ms to 95ms p99, 74% Postgres QPS reduction, 15% TTL jitter)."
            ),
            "Added canonical row lock ordering and bounded worker-queue backpressure.",
        ],
        remaining_gaps=[
            "Quantify maximum Redis replica lag tolerance during stale-while-revalidate failover.",
        ],
        verdict=(
            f"Clear +{r_overall - p_overall} point leap across technical rigor, metrics, and "
            "vocal pacing. Answers shifted from rushed and filler-heavy to crisp senior depth."
        ),
    ).model_dump()

    await _seed_session_if_missing(
        db,
        session_id=SESSION_ID_TECH_VOICE_POLISH,
        session_kwargs={
            "user_id": user_id,
            "parent_session_id": SESSION_ID_TECH_VOICE_PARENT,
            "retake_type": "polish",
            "preset_id": "nodejs-backend",
            "target_role": "Backend Engineer",
            "title": "Backend Engineer — Technical (Polish Retake)",
            "status": "completed",
            "modality": "voice",
            "eval_mode": "exam",
            "round_type": "technical",
            "persona": "skeptical_hiring_manager",
            "company_style": "none",
            "candidate_level": "mid",
            "target_level": "senior",
            "adaptive_difficulty": False,
            "length_preset": "sprint_10m",
            "time_limit_sec": 120,
            "think_time_sec": 6,
            "warmup_enabled": True,
            "topic": "Node.js, REST & async APIs, PostgreSQL, caching, queues, and reliability",
            "context_brief": {
                "matched_skills": ["Node.js", "Redis", "PostgreSQL"],
                "missing_jd_skills": ["Worker thread backpressure"],
                "claimed_projects_to_probe": ["Payments API latency optimization"],
                "stretch_gap_summary": "Demonstrate senior-level metric rigor and lock ordering.",
                "custom_vocab": ["Node.js", "PostgreSQL", "singleflight", "pg_stat_activity"],
            },
            "question_plan": tech_question_plan,
            "attempted_core_questions": 3,
            "hints_used_count": 0,
            "overall_score": r_overall,
            "letter_grade": r_grade,
            "created_at": r_created,
            "evaluating_started_at": r_created + timedelta(minutes=9, seconds=30),
            "completed_at": r_created + timedelta(minutes=10),
        },
        turns_data=r_turns_data,
        report_kwargs={
            "id": uuid.uuid5(_DEMO_NAMESPACE, "report:tech-voice-polish"),
            "rubric_scores": r_rubric,
            "question_evaluations": [
                {
                    "question_index": 0,
                    "question_text": tech_question_plan[0]["question"],
                    "score": 9.0,
                    "evidence_quote": (
                        "Offloading validation and bounding worker queues cut p99 latency "
                        "down to 95ms."
                    ),
                    "whats_good": (
                        "Paired V8 CPU profiling with bounded queues and 680ms->95ms metric."
                    ),
                    "whats_missing": "Could mention memory ceiling alarms on worker pool overflow.",
                    "how_to_improve": "Specify 429 shedding threshold when queue depth saturates.",
                    "confidence": "high",
                    "confidence_reason": "Clear metrics and bounded design.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "After V8 CPU profiling showed synchronous JSON parsing blocking the loop "
                        "at 680ms p99, I moved validation to a bounded worker pool with 429 load "
                        "shedding, holding p99 under 95ms."
                    ),
                },
                {
                    "question_index": 1,
                    "question_text": tech_question_plan[1]["question"],
                    "score": 8.8,
                    "evidence_quote": (
                        "combined request singleflight coalescing with randomized 15-percent TTL "
                        "jitter and stale-while-revalidate serving"
                    ),
                    "whats_good": (
                        "Covered singleflight, TTL jitter, stale-while-revalidate, and 74% QPS win."
                    ),
                    "whats_missing": "Maximum replica lag bound during failover.",
                    "how_to_improve": "State exact stale TTL ceiling for stale-while-revalidate.",
                    "confidence": "high",
                    "confidence_reason": "Strong architectural synthesis.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "We combined singleflight coalescing, 15% TTL jitter, and a 30-second "
                        "stale-while-revalidate cap to cut Postgres primary read QPS by 74%."
                    ),
                },
                {
                    "question_index": 2,
                    "question_text": tech_question_plan[2]["question"],
                    "score": 8.6,
                    "evidence_quote": (
                        "enforce canonical row lock ordering, deploy partial indexes with "
                        "CREATE INDEX CONCURRENTLY, and bound 40P01 retries with exponential jitter"
                    ),
                    "whats_good": (
                        "Addressed root deadlock ordering, safe rollouts, and 40P01 retries."
                    ),
                    "whats_missing": (
                        "Lock_timeout guardrail during CONCURRENTLY metadata validation."
                    ),
                    "how_to_improve": "Mention setting lock_timeout = '2s' before index creation.",
                    "confidence": "high",
                    "confidence_reason": "Complete and production-grounded response.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "I inspect pg_stat_activity and pg_locks, enforce canonical row lock "
                        "ordering, and run CREATE INDEX CONCURRENTLY guarded by a 2s lock_timeout."
                    ),
                },
            ],
            "annotated_transcript": r_annotated,
            "red_flags": [],
            "areas_of_improvement": [
                {
                    "area": "Failover Staleness Bounds",
                    "priority": "medium",
                    "actionable_tip": (
                        "Pair stale-while-revalidate proposals with explicit replica lag SLOs."
                    ),
                }
            ],
            "voice_delivery_metrics": r_vdm,
            "closing_questions_grade": {
                "score": 9.0,
                "feedback": "Senior-level alignment question on cross-team SLO error budgets.",
            },
            "retake_comparison": retake_comp,
        },
    )


async def _seed_text_sessions(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> None:
    # --- Session 3: Text Mode, Exam, Behavioral ---
    beh_plan = [
        {
            "index": 0,
            "question": (
                "Tell me about a high-risk technical migration or schema change you owned "
                "end to end."
            ),
            "competency": "Ownership & Action",
            "target_depth": 4,
        },
        {
            "index": 1,
            "question": (
                "Describe a time you disagreed with a peer or partner team on architecture "
                "and how you resolved it."
            ),
            "competency": "Self-Awareness",
            "target_depth": 4,
        },
        {
            "index": 2,
            "question": (
                "Tell me about a production incident where you had incomplete data under "
                "deadline pressure."
            ),
            "competency": "Measurable Impact",
            "target_depth": 4,
        },
    ]

    beh_created = now - timedelta(days=5)
    beh_q0_ans = (
        "Our checkout database had an unindexed JSONB billing column causing 2.4-second lock "
        "waits on a 400M-row table. I owned the zero-downtime migration: I built a dual-write "
        "trigger, backfilled in throttled batches of 5,000 rows keeping replication lag under "
        "100ms, ran shadow-read parity checks for 48 hours, and cut over via feature flag, "
        "reducing checkout lock timeouts by 98% with zero failed orders."
    )
    beh_q1_ans = (
        "Platform and Payments disagreed on whether billing events needed synchronous gRPC "
        "validation or an outbox queue. I wrote a 1-page failure-mode RFC comparing p99 latency "
        "budgets, ran a load benchmark, and aligned both leads on transactional outbox delivery "
        "with idempotency keys, cutting cross-service outage blast radius."
    )
    beh_q2_ans = (
        "During a Black Friday traffic surge, read replicas fell behind by 45 seconds while "
        "metrics dashboards lagged. I triaged via pg_stat_replication, disabled non-critical "
        "analytics exports to free WAL bandwidth, and later instituted automated lag circuit "
        "breakers."
    )

    beh_turns = [
        {
            "id": _demo_turn_id("behavioral-exam", 0),
            "turn_index": 0,
            "phase": "warmup",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "Welcome! Before we begin our Software Engineer behavioral questions, tell me a "
                "little about your background and what motivates your engineering work."
            ),
            "created_at": beh_created + timedelta(seconds=10),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 1),
            "turn_index": 1,
            "phase": "warmup",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": (
                "I'm a backend-leaning software engineer focused on reliability, clean data "
                "modeling, and helping teams ship high-confidence migrations."
            ),
            "created_at": beh_created + timedelta(seconds=45),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 2),
            "turn_index": 2,
            "phase": "core",
            "question_index": 0,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": beh_plan[0]["question"],
            "created_at": beh_created + timedelta(minutes=1),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 3),
            "turn_index": 3,
            "phase": "core",
            "question_index": 0,
            "speaker": "candidate",
            "action_type": "clarify",
            "transcript": (
                "Should I focus on a database schema migration with live traffic constraints?"
            ),
            "clarification_quality": "smart",
            "created_at": beh_created + timedelta(minutes=1, seconds=30),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 4),
            "turn_index": 4,
            "phase": "core",
            "question_index": 0,
            "speaker": "interviewer",
            "action_type": "clarify",
            "transcript": "Yes — focus on live traffic constraints and rollback safety.",
            "created_at": beh_created + timedelta(minutes=1, seconds=45),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 5),
            "turn_index": 5,
            "phase": "core",
            "question_index": 0,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": beh_q0_ans,
            "created_at": beh_created + timedelta(minutes=3),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 6),
            "turn_index": 6,
            "phase": "core",
            "question_index": 1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": beh_plan[1]["question"],
            "created_at": beh_created + timedelta(minutes=4),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 7),
            "turn_index": 7,
            "phase": "core",
            "question_index": 1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": beh_q1_ans,
            "created_at": beh_created + timedelta(minutes=5),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 8),
            "turn_index": 8,
            "phase": "core",
            "question_index": 2,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": beh_plan[2]["question"],
            "created_at": beh_created + timedelta(minutes=6),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 9),
            "turn_index": 9,
            "phase": "core",
            "question_index": 2,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": beh_q2_ans,
            "created_at": beh_created + timedelta(minutes=7),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 10),
            "turn_index": 10,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": "What questions do you have for me about engineering leadership here?",
            "created_at": beh_created + timedelta(minutes=8),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 11),
            "turn_index": 11,
            "phase": "closing",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": (
                "How do staff engineers mentor mid-level owners through high-risk launches?"
            ),
            "created_at": beh_created + timedelta(minutes=9),
        },
        {
            "id": _demo_turn_id("behavioral-exam", 12),
            "turn_index": 12,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": "We pair owners with staff reviewers at RFC stage. Great chatting today!",
            "created_at": beh_created + timedelta(minutes=9, seconds=30),
        },
    ]

    beh_rubric = [
        {
            "pillar": "Situation Clarity",
            "score": 8.5,
            "rationale": "Framed scale (400M rows, 2.4s lock waits) cleanly upfront.",
        },
        {
            "pillar": "Ownership & Action",
            "score": 8.5,
            "rationale": (
                "Rewarded smart clarification on constraints and end-to-end RFC leadership."
            ),
        },
        {
            "pillar": "Measurable Impact",
            "score": 8.0,
            "rationale": (
                "Strong 98% lock-timeout reduction on Q1; Q2 lacked quantitative recovery time."
            ),
        },
        {
            "pillar": "Structure (STAR)",
            "score": 8.0,
            "rationale": "Consistent STAR progression across all three behavioral examples.",
        },
        {
            "pillar": "Self-Awareness",
            "score": 8.0,
            "rationale": (
                "Showed constructive RFC alignment and proactive post-incident follow-through."
            ),
        },
    ]
    beh_overall = compute_overall_score(beh_rubric)
    beh_grade = compute_letter_grade(beh_overall)
    beh_turns_by_idx = {int(t["turn_index"]): t for t in beh_turns}

    await _seed_session_if_missing(
        db,
        session_id=SESSION_ID_BEHAVIORAL_EXAM,
        session_kwargs={
            "user_id": user_id,
            "parent_session_id": None,
            "retake_type": None,
            "preset_id": "faang-behavioral",
            "target_role": "Software Engineer",
            "title": "Software Engineer — Behavioral",
            "status": "completed",
            "modality": "text",
            "eval_mode": "exam",
            "round_type": "behavioral",
            "persona": "bar_raiser",
            "company_style": "faang_lp",
            "candidate_level": "mid",
            "target_level": "senior",
            "adaptive_difficulty": True,
            "length_preset": "sprint_10m",
            "time_limit_sec": None,
            "think_time_sec": 6,
            "warmup_enabled": True,
            "topic": "Leadership principles, ownership, disagreement, delivery under pressure",
            "context_brief": {
                "matched_skills": ["Ownership", "RFC Leadership"],
                "missing_jd_skills": [],
                "claimed_projects_to_probe": [],
                "stretch_gap_summary": "Demonstrate senior cross-team influence and metrics.",
                "custom_vocab": ["JSONB", "gRPC", "pg_stat_replication"],
            },
            "question_plan": beh_plan,
            "attempted_core_questions": 3,
            "hints_used_count": 0,
            "overall_score": beh_overall,
            "letter_grade": beh_grade,
            "created_at": beh_created,
            "evaluating_started_at": beh_created + timedelta(minutes=10),
            "completed_at": beh_created + timedelta(minutes=11),
        },
        turns_data=beh_turns,
        report_kwargs={
            "id": uuid.uuid5(_DEMO_NAMESPACE, "report:behavioral-exam"),
            "rubric_scores": beh_rubric,
            "question_evaluations": [
                {
                    "question_index": 0,
                    "question_text": beh_plan[0]["question"],
                    "score": 8.8,
                    "evidence_quote": (
                        "reducing checkout lock timeouts by 98% with zero failed orders"
                    ),
                    "whats_good": "Scoped live constraints first and quantified lag + 98% outcome.",
                    "whats_missing": "Explicit rollback criteria during dual-write shadow checks.",
                    "how_to_improve": "State exact parity mismatch threshold that triggers abort.",
                    "confidence": "high",
                    "confidence_reason": "Rich technical and STAR detail.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "With checkout locks hitting 2.4s on a 400M-row table, I authored the "
                        "dual-write migration plan, throttled backfills under 100ms lag, and cut "
                        "lock timeouts by 98% with zero order loss."
                    ),
                },
                {
                    "question_index": 1,
                    "question_text": beh_plan[1]["question"],
                    "score": 8.0,
                    "evidence_quote": (
                        "wrote a 1-page failure-mode RFC comparing p99 latency budgets"
                    ),
                    "whats_good": (
                        "Used objective benchmarks instead of opinion to resolve disagreement."
                    ),
                    "whats_missing": "Exact latency benchmark numbers and dissent compromise.",
                    "how_to_improve": (
                        "Include the specific concession you offered the partner team."
                    ),
                    "confidence": "high",
                    "confidence_reason": "Clear alignment story.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "When Platform pushed for synchronous gRPC, I drafted a 1-page failure "
                        "RFC and benchmarked outbox delivery, winning alignment on transactional "
                        "outbox with idempotency keys."
                    ),
                },
                {
                    "question_index": 2,
                    "question_text": beh_plan[2]["question"],
                    "score": 7.8,
                    "evidence_quote": (
                        "disabled non-critical analytics exports to free WAL bandwidth"
                    ),
                    "whats_good": (
                        "Decisive triage under lag and permanent follow-up circuit breaker."
                    ),
                    "whats_missing": "Total time to recovery (TTR) and customer impact metric.",
                    "how_to_improve": "Quantify how quickly replica lag dropped back under SLO.",
                    "confidence": "medium",
                    "confidence_reason": "Strong triage actions; recovery duration omitted.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "When replicas lagged 45s on Black Friday, I shed non-critical analytics "
                        "exports via pg_stat_replication diagnostics and shipped automated lag "
                        "circuit breakers the next sprint."
                    ),
                },
            ],
            "annotated_transcript": _build_aligned_segments(
                [
                    {
                        "turn_index": 5,
                        "text": "reducing checkout lock timeouts by 98% with zero failed orders",
                        "label": "strong",
                        "tooltip_note": "Strong quantified business and reliability impact.",
                    },
                    {
                        "turn_index": 7,
                        "text": "cutting cross-service outage blast radius",
                        "label": "vague",
                        "tooltip_note": "Specify exact latency or availability win after rollout.",
                    },
                    {
                        "turn_index": 9,
                        "text": "instituted automated lag circuit breakers",
                        "label": "strong",
                        "tooltip_note": "Shows durable systemic remediation beyond hotfixing.",
                    },
                ],
                beh_turns_by_idx,
                is_voice=False,
            ),
            "red_flags": [],
            "areas_of_improvement": [
                {
                    "area": "Explicit Incident TTR Metrics",
                    "priority": "medium",
                    "actionable_tip": (
                        "Always state exact detection-to-recovery minutes on incident stories."
                    ),
                }
            ],
            "voice_delivery_metrics": None,
            "closing_questions_grade": {
                "score": 8.5,
                "feedback": "Strong growth-oriented question on senior mentorship expectations.",
            },
            "retake_comparison": None,
        },
    )

    # --- Session 4: Text Mode, Coach, Case Study ---
    case_plan = [
        {
            "index": 0,
            "question": (
                "Checkout conversion on mobile dropped 12% over two weeks. How would you "
                "decompose the drop and isolate root causes?"
            ),
            "competency": "Problem Framing",
            "target_depth": 3,
        },
        {
            "index": 1,
            "question": (
                "Suppose adding one-click express pay lifts conversion by 8% but risks "
                "higher refund rates. How do you size the net impact?"
            ),
            "competency": "Quantitative Reasoning",
            "target_depth": 3,
        },
        {
            "index": 2,
            "question": (
                "How would you roll out express pay over 30 days and decide whether to ship GA?"
            ),
            "competency": "Synthesis",
            "target_depth": 3,
        },
    ]

    case_created = now - timedelta(days=3)
    case_q0_ans = (
        "I would segment the 12% funnel drop across OS version, payment method, and step-level "
        "latency—separating app release regressions from PSP gateway timeouts and pricing friction."
    )
    case_q1_ans = (
        "With 100k monthly checkouts at $80 AOV and 15% gross margin, an 8% relative lift on "
        "40% conversion adds 3,200 orders ($38.4k margin), while a 1.5% refund spike at $12 "
        "handling cost consumes ~$6k—leaving +$32.4k net monthly contribution."
    )
    case_q2_ans = (
        "Launch a 10% -> 50% geo-balanced A/B test gated on checkout completion, chargeback rate, "
        "and 14-day net contribution margin before promoting to 100% GA."
    )

    case_turns = [
        {
            "id": _demo_turn_id("case-coach", 0),
            "turn_index": 0,
            "phase": "core",
            "question_index": 0,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                f"Great to meet you — let's dive straight in. {case_plan[0]['question']}"
            ),
            "created_at": case_created + timedelta(seconds=10),
        },
        {
            "id": _demo_turn_id("case-coach", 1),
            "turn_index": 1,
            "phase": "core",
            "question_index": 0,
            "speaker": "interviewer",
            "action_type": "hint",
            "transcript": (
                "Coach Nudge: Split internal funnel telemetry (step latency, release version) "
                "from external factors (payment gateway failures, seasonality)."
            ),
            "created_at": case_created + timedelta(seconds=40),
        },
        {
            "id": _demo_turn_id("case-coach", 2),
            "turn_index": 2,
            "phase": "core",
            "question_index": 0,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": case_q0_ans,
            "coach_feedback": (
                "Crisp MECE split across client version, PSP reliability, and funnel step latency."
            ),
            "created_at": case_created + timedelta(minutes=2),
        },
        {
            "id": _demo_turn_id("case-coach", 3),
            "turn_index": 3,
            "phase": "core",
            "question_index": 1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": case_plan[1]["question"],
            "created_at": case_created + timedelta(minutes=3),
        },
        {
            "id": _demo_turn_id("case-coach", 4),
            "turn_index": 4,
            "phase": "core",
            "question_index": 1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": case_q1_ans,
            "coach_feedback": (
                "Good unit-economics structure; next also verify repeat purchase cannibalization."
            ),
            "created_at": beh_pad(case_created, minutes=4),
        },
        {
            "id": _demo_turn_id("case-coach", 5),
            "turn_index": 5,
            "phase": "core",
            "question_index": 2,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": case_plan[2]["question"],
            "created_at": beh_pad(case_created, minutes=5),
        },
        {
            "id": _demo_turn_id("case-coach", 6),
            "turn_index": 6,
            "phase": "core",
            "question_index": 2,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": case_q2_ans,
            "coach_feedback": "Clear phased experiment gates tying conversion to 14-day margin.",
            "created_at": beh_pad(case_created, minutes=6),
        },
        {
            "id": _demo_turn_id("case-coach", 7),
            "turn_index": 7,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": (
                "That covers the case scenarios. What questions do you have about our product team?"
            ),
            "created_at": beh_pad(case_created, minutes=7),
        },
        {
            "id": _demo_turn_id("case-coach", 8),
            "turn_index": 8,
            "phase": "closing",
            "question_index": -1,
            "speaker": "candidate",
            "action_type": "answer",
            "transcript": "No extra questions today — appreciate the structured case feedback!",
            "created_at": beh_pad(case_created, minutes=8),
        },
        {
            "id": _demo_turn_id("case-coach", 9),
            "turn_index": 9,
            "phase": "closing",
            "question_index": -1,
            "speaker": "interviewer",
            "action_type": "question",
            "transcript": "Great working through the numbers with you. Good luck!",
            "created_at": beh_pad(case_created, minutes=8, seconds=20),
        },
    ]

    case_rubric = [
        {"pillar": "Problem Framing", "score": 8.0, "rationale": "Clean MECE decomposition."},
        {"pillar": "Structured Breakdown", "score": 8.0, "rationale": "Logical funnel split."},
        {
            "pillar": "Quantitative Reasoning",
            "score": 7.5,
            "rationale": "Solid net margin math, though cannibalization was missed.",
        },
        {"pillar": "Business Judgment", "score": 8.0, "rationale": "Included refund costs."},
        {"pillar": "Synthesis", "score": 7.5, "rationale": "Clear A/B guardrail criteria."},
    ]
    case_overall = compute_overall_score(case_rubric)
    case_grade = compute_letter_grade(case_overall)
    case_turns_by_idx = {int(t["turn_index"]): t for t in case_turns}

    await _seed_session_if_missing(
        db,
        session_id=SESSION_ID_CASE_COACH,
        session_kwargs={
            "user_id": user_id,
            "parent_session_id": None,
            "retake_type": None,
            "preset_id": "product-case-study",
            "target_role": "Product Manager",
            "title": "Product Manager — Case Study",
            "status": "completed",
            "modality": "text",
            "eval_mode": "coach",
            "round_type": "case_study",
            "persona": "startup_founder",
            "company_style": "consulting_case",
            "candidate_level": "mid",
            "target_level": "mid",
            "adaptive_difficulty": True,
            "length_preset": "sprint_10m",
            "time_limit_sec": None,
            "think_time_sec": 6,
            "warmup_enabled": False,
            "topic": "Product strategy, metric decomposition, prioritization & market trade-offs",
            "context_brief": {
                "matched_skills": ["Product Analytics", "A/B Experimentation"],
                "missing_jd_skills": [],
                "claimed_projects_to_probe": [],
                "stretch_gap_summary": "",
                "custom_vocab": ["AOV", "PSP", "MECE"],
            },
            "question_plan": case_plan,
            "attempted_core_questions": 3,
            "hints_used_count": 1,
            "overall_score": case_overall,
            "letter_grade": case_grade,
            "created_at": case_created,
            "evaluating_started_at": beh_pad(case_created, minutes=9),
            "completed_at": beh_pad(case_created, minutes=10),
        },
        turns_data=case_turns,
        report_kwargs={
            "id": uuid.uuid5(_DEMO_NAMESPACE, "report:case-coach"),
            "rubric_scores": case_rubric,
            "question_evaluations": [
                {
                    "question_index": 0,
                    "question_text": case_plan[0]["question"],
                    "score": 8.0,
                    "evidence_quote": (
                        "segment the 12% funnel drop across OS version, payment method, and "
                        "step-level latency"
                    ),
                    "whats_good": "Separated internal release issues from external PSP latency.",
                    "whats_missing": "Cohort split between new vs returning buyers.",
                    "how_to_improve": "Ask about traffic mix shifts upfront before hypothesizing.",
                    "confidence": "high",
                    "confidence_reason": "Clear diagnostic breakdown after one hint.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "First I isolate traffic mix shifts (new vs returning), then segment the "
                        "12% conversion drop by OS build, PSP failure code, and checkout step p95."
                    ),
                },
                {
                    "question_index": 1,
                    "question_text": case_plan[1]["question"],
                    "score": 7.6,
                    "evidence_quote": "leaving +$32.4k net monthly contribution",
                    "whats_good": "Balanced gross margin lift against refund handling cost.",
                    "whats_missing": "Did not test cannibalization of lower-fee payment methods.",
                    "how_to_improve": (
                        "Subtract payment processing fee delta across migrated volume."
                    ),
                    "confidence": "high",
                    "confidence_reason": "Explicit arithmetic steps provided.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "Using 100k checkouts at $80 AOV and 15% margin, express pay nets +$32.4k "
                        "after refund costs—subject to verifying PSP fee delta on shifted orders."
                    ),
                },
                {
                    "question_index": 2,
                    "question_text": case_plan[2]["question"],
                    "score": 7.8,
                    "evidence_quote": (
                        "gated on checkout completion, chargeback rate, and 14-day net "
                        "contribution margin"
                    ),
                    "whats_good": (
                        "Tied experiment promotion to delayed refund/chargeback guardrails."
                    ),
                    "whats_missing": "Minimum sample size / power horizon for 14-day window.",
                    "how_to_improve": "Confirm statistical power before expanding from 10% to 50%.",
                    "confidence": "high",
                    "confidence_reason": "Practical staged rollout criteria.",
                    "timed_out": False,
                    "timeout_diagnosis": None,
                    "own_voice_rewrite": (
                        "I'd run a 10% -> 50% A/B ramp powered for 14-day net contribution margin "
                        "with an automatic rollback if chargebacks exceed 0.4%."
                    ),
                },
            ],
            "annotated_transcript": _build_aligned_segments(
                [
                    {
                        "turn_index": 2,
                        "text": "separating app release regressions from PSP gateway timeouts",
                        "label": "strong",
                        "tooltip_note": "Cleanly isolates internal vs third-party causes.",
                    },
                    {
                        "turn_index": 4,
                        "text": "leaving +$32.4k net monthly contribution",
                        "label": "strong",
                        "tooltip_note": "Strong net contribution calculation.",
                    },
                    {
                        "turn_index": 6,
                        "text": "14-day net contribution margin",
                        "label": "strong",
                        "tooltip_note": "Accounts for delayed refund realization.",
                    },
                ],
                case_turns_by_idx,
                is_voice=False,
            ),
            "red_flags": [],
            "areas_of_improvement": [
                {
                    "area": "Payment Mix Cannibalization",
                    "priority": "high",
                    "actionable_tip": (
                        "Include processing fee cannibalization in checkout unit-economics trees."
                    ),
                }
            ],
            "voice_delivery_metrics": None,
            "closing_questions_grade": None,
            "retake_comparison": None,
        },
    )


def beh_pad(base: datetime, *, minutes: int = 0, seconds: int = 0) -> datetime:
    return base + timedelta(minutes=minutes, seconds=seconds)


async def _seed_stories_and_checklist(db: AsyncSession, user_id: uuid.UUID) -> None:
    # Check whether the behavioral source turn exists (in case user manually deleted Session 3)
    beh_turn_id = _demo_turn_id("behavioral-exam", 5)
    has_beh_turn = (
        await db.execute(select(SessionTurn.id).where(SessionTurn.id == beh_turn_id))
    ).scalar_one_or_none() is not None

    stories_specs = [
        {
            "id": _demo_story_id("zero-downtime-checkout-migration"),
            "source_turn_id": beh_turn_id if has_beh_turn else None,
            "title": "Zero-Downtime Checkout Schema Migration",
            "situation": (
                "Our checkout database experienced 2.4-second lock waits on a 400M-row table "
                "due to an unindexed JSONB billing column during peak traffic."
            ),
            "task": (
                "Migrate queries onto an indexed column without blocking live checkout writes "
                "or risking order failures."
            ),
            "action": (
                "Authored a dual-write trigger, throttled backfills in 5,000-row batches keeping "
                "replica lag under 100ms, and verified shadow-read parity for 48 hours."
            ),
            "result": (
                "Cut checkout lock timeouts by 98% across live traffic with zero failed orders."
            ),
            "tags": ["ownership", "risk-mitigation", "tell-me-about-a-time", "system-tradeoff"],
        },
        {
            "id": _demo_story_id("cross-team-outbox-alignment"),
            "source_turn_id": None,
            "title": "Resolving Cross-Team Outbox vs gRPC Disagreement",
            "situation": (
                "Platform and Payments disagreed on whether billing events required synchronous "
                "gRPC calls or asynchronous transactional outbox delivery."
            ),
            "task": (
                "Align both engineering leads on a resilient integration contract before the Q4 "
                "billing launch."
            ),
            "action": (
                "Wrote a 1-page failure-mode RFC comparing p99 latency budgets and ran a fault-"
                "injection benchmark proving downstream availability decoupling."
            ),
            "result": (
                "Secured agreement on transactional outbox + idempotency keys, cutting cross-"
                "service outage blast radius and shipping 1 week ahead of target."
            ),
            "tags": ["conflict", "leadership", "cross-team-conflict", "stakeholder-alignment"],
        },
        {
            "id": _demo_story_id("black-friday-replica-lag-recovery"),
            "source_turn_id": None,
            "title": "Triage & Remediation of Black Friday Replica Lag",
            "situation": (
                "During peak Black Friday checkout load, Postgres read replicas fell 45 seconds "
                "behind while monitoring dashboards lagged."
            ),
            "task": (
                "Restore replica freshness immediately with incomplete telemetry and prevent "
                "recurrence."
            ),
            "action": (
                "Inspected pg_stat_replication directly, shed non-critical analytics exports to "
                "free WAL bandwidth, and later automated replica-lag circuit breakers."
            ),
            "result": (
                "Restored replica lag under 200ms within 6 minutes and prevented stale reads "
                "across subsequent peak events."
            ),
            "tags": ["failure", "ambiguity", "incident-postmortem", "scalability"],
        },
    ]

    for spec in stories_specs:
        existing = (
            await db.execute(select(StoryBankEntry).where(StoryBankEntry.id == spec["id"]))
        ).scalar_one_or_none()
        if existing is None:
            db.add(StoryBankEntry(user_id=user_id, **spec))

    # Map existing session IDs so FK source_session_id stays valid even after user deletes
    existing_sessions = set(
        (
            await db.execute(
                select(InterviewSession.id).where(
                    InterviewSession.id.in_(
                        [
                            SESSION_ID_TECH_VOICE_PARENT,
                            SESSION_ID_TECH_VOICE_POLISH,
                            SESSION_ID_BEHAVIORAL_EXAM,
                            SESSION_ID_CASE_COACH,
                        ]
                    )
                )
            )
        )
        .scalars()
        .all()
    )

    checklist_specs = [
        {
            "id": _demo_checklist_id("cache-failover-bounds"),
            "source_session_id": SESSION_ID_TECH_VOICE_POLISH,
            "target_role": "Backend Engineer",
            "topic": "Cache Stampede & Failover",
            "action_item": (
                "Quantify stale-while-revalidate bounds and Redis cluster failover behavior "
                "under replica lag."
            ),
            "is_completed": False,
        },
        {
            "id": _demo_checklist_id("vocal-pacing-fillers"),
            "source_session_id": SESSION_ID_TECH_VOICE_PARENT,
            "target_role": "Backend Engineer",
            "topic": "Vocal Pacing & Fillers",
            "action_item": (
                "Pause silently for 0.5s between architectural layers instead of bridging with "
                "'um' or 'basically'."
            ),
            "is_completed": True,
        },
        {
            "id": _demo_checklist_id("postgres-lock-ordering"),
            "source_session_id": SESSION_ID_TECH_VOICE_PARENT,
            "target_role": "Backend Engineer",
            "topic": "PostgreSQL Concurrency",
            "action_item": (
                "Walk through CREATE INDEX CONCURRENTLY lock phases and bounded 40P01 deadlock "
                "retry jitter."
            ),
            "is_completed": False,
        },
        {
            "id": _demo_checklist_id("behavioral-ttr-metrics"),
            "source_session_id": SESSION_ID_BEHAVIORAL_EXAM,
            "target_role": "Software Engineer",
            "topic": "STAR Quantification",
            "action_item": (
                "Anchor every behavioral incident story with explicit time-to-recovery minutes "
                "and customer impact metrics."
            ),
            "is_completed": False,
        },
        {
            "id": _demo_checklist_id("case-cannibalization-tree"),
            "source_session_id": SESSION_ID_CASE_COACH,
            "target_role": "Product Manager",
            "topic": "Metric Tree Sizing",
            "action_item": (
                "Account for payment processing fee cannibalization and 14-day refund cohorts in "
                "checkout case math."
            ),
            "is_completed": False,
        },
    ]

    for item in checklist_specs:
        existing_chk = (
            await db.execute(select(StudyChecklistItem).where(StudyChecklistItem.id == item["id"]))
        ).scalar_one_or_none()
        if existing_chk is None:
            src_id = (
                item["source_session_id"]
                if item["source_session_id"] in existing_sessions
                else None
            )
            db.add(
                StudyChecklistItem(
                    id=item["id"],
                    user_id=user_id,
                    source_session_id=src_id,
                    target_role=item["target_role"],
                    topic=item["topic"],
                    action_item=item["action_item"],
                    is_completed=item["is_completed"],
                )
            )


async def seed_demo_data(db: AsyncSession) -> User:
    """Idempotently seed the Demo Studio user, 4 sessions, audio clips, stories, and checklist."""
    demo_user = await ensure_demo_user(db)
    now = datetime.now(UTC)

    await _seed_voice_pair(db, demo_user.id, now)
    await _seed_text_sessions(db, demo_user.id, now)
    await db.flush()
    await _seed_stories_and_checklist(db, demo_user.id)
    await db.commit()
    return demo_user


async def seed_demo() -> None:
    async with async_session_maker() as db:
        await seed_demo_data(db)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_demo())

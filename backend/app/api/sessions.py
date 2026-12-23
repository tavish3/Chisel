import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Command
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sse_starlette.event import ServerSentEvent
from sse_starlette.sse import EventSourceResponse

from app.core import sse as sse_module
from app.core.security import get_current_user
from app.core.sse import evaluation_bus
from app.core.storage import storage_provider
from app.db.models import InterviewSession, Resume, SessionTurn, User
from app.db.session import async_session_maker, get_db
from app.graphs.post_interview.graph import run_post_interview_evaluation
from app.schemas.report import RetryEvaluationResponse
from app.schemas.session import (
    LastInterviewerTurn,
    PauseResponse,
    ResumeSessionResponse,
    RetakeCreateRequest,
    SessionCreatedResponse,
    SessionCreateRequest,
    SessionDetailResponse,
    SessionListResponse,
    SessionSummaryResponse,
    SessionTurnResponse,
)
from app.schemas.turn import TurnActionType, TurnResumePayload
from app.services.document_parser import build_gap_analysis
from app.services.gemini_client import (
    UNTRUSTED_XML_BOUNDARY,
    ainvoke_with_retry,
    format_gemini_error_message,
    is_rate_limit_error,
)
from app.services.presets import (
    PRESET_BY_ID,
    ROUND_CONFIGS,
    TARGET_LEVEL_RANK,
    is_stretch_role,
)
from app.services.stt_service import transcribe_live
from app.services.tts_service import TTSSynthesisError, synthesize_speech

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions", tags=["sessions"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

_session_locks: dict[uuid.UUID, asyncio.Lock] = {}


def get_session_lock(session_id: uuid.UUID) -> asyncio.Lock:
    lock = _session_locks.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        _session_locks[session_id] = lock
    return lock


class _TitleAndRoleOutput(BaseModel):
    target_role: str
    title: str


def _deterministic_role_and_title(
    preset_id: str | None,
    topic: str | None,
    round_type: str,
) -> tuple[str, str]:
    preset = PRESET_BY_ID.get(preset_id) if preset_id else None
    if preset is not None:
        role = preset.default_role
    elif topic and topic.strip():
        cleaned = " ".join(topic.strip().split())
        role = cleaned[:60]
    else:
        role = "General Role"
    round_label = ROUND_CONFIGS[round_type].label
    title = f"{role} — {round_label}"
    return role, title


async def _generate_title_and_role(
    preset_id: str | None,
    topic: str | None,
    jd_text: str | None,
    custom_description: str | None,
    resume_json: dict | None,
    round_type: str,
) -> tuple[str, str]:
    fallback_role, fallback_title = _deterministic_role_and_title(preset_id, topic, round_type)
    preset = PRESET_BY_ID.get(preset_id) if preset_id else None
    system_prompt = (
        "Extract a clean canonical target_role (2-4 words, e.g. 'Backend Engineer', "
        "'Product Manager', 'Full-Stack Engineer') and a concise interview session title "
        "(under 60 chars).\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    prompt = (
        f"Round Type: {round_type}\n"
        f"Preset: {preset.name if preset else 'None'} (default role: "
        f"{preset.default_role if preset else 'None'})\n"
        f"<interview_topic>{topic or 'None'}</interview_topic>\n"
        f"<custom_description>{custom_description or 'None'}</custom_description>\n"
        f"<job_description>{(jd_text or '')[:1200]}</job_description>\n"
        f"<candidate_resume>{(resume_json or {}).get('summary', '')[:500]}</candidate_resume>"
    )
    try:
        out: _TitleAndRoleOutput = await ainvoke_with_retry(
            [SystemMessage(content=system_prompt), HumanMessage(content=prompt)],
            thinking_level="minimal",
            structured_schema=_TitleAndRoleOutput,
        )
        target_role = out.target_role.strip()[:80] or fallback_role
        title = out.title.strip()[:100] or fallback_title
        return target_role, title
    except Exception as exc:
        logger.warning("Title/role LLM call failed, using deterministic fallback: %s", exc)
        return fallback_role, fallback_title


async def _get_owned_session(
    db: AsyncSession,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    with_details: bool = False,
) -> InterviewSession:
    stmt = select(InterviewSession).where(
        InterviewSession.id == session_id,
        InterviewSession.user_id == user_id,
    )
    if with_details:
        stmt = stmt.options(
            selectinload(InterviewSession.turns),
            selectinload(InterviewSession.report),
        )
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return session


def _turn_model_from_msg(
    session_id: uuid.UUID,
    turn_index: int,
    msg: dict[str, Any],
) -> SessionTurn:
    clar_q = msg.get("clarification_quality")
    if clar_q == "none":
        clar_q = None
    return SessionTurn(
        session_id=session_id,
        turn_index=turn_index,
        phase=str(msg["phase"]),
        question_index=int(msg["question_index"]),
        speaker=str(msg["role"]),
        action_type=str(msg["action_type"]),
        transcript=str(msg["content"]),
        audio_path=msg.get("audio_path"),
        duration_sec=msg.get("duration_sec"),
        scratchpad_snapshot=msg.get("scratchpad_snapshot"),
        timed_out=bool(msg.get("timed_out", False)),
        clarification_quality=clar_q,
        coach_feedback=msg.get("coach_feedback"),
    )


def _persist_new_messages(
    db: AsyncSession,
    session_id: uuid.UUID,
    start_turn_index: int,
    new_msgs: list[dict[str, Any]],
) -> list[tuple[int, dict[str, Any]]]:
    persisted: list[tuple[int, dict[str, Any]]] = []
    for offset, msg in enumerate(new_msgs):
        idx = start_turn_index + offset
        db.add(_turn_model_from_msg(session_id, idx, msg))
        persisted.append((idx, msg))
    return persisted


def _apply_finish_status(session: InterviewSession, attempted_core: int) -> tuple[str, bool]:
    if attempted_core == 0:
        session.status = "partial"
        return "partial", False
    session.status = "evaluating"
    session.evaluating_started_at = datetime.now(UTC)
    return "evaluating", True


def _serialize_report(report: Any) -> dict[str, Any] | None:
    if report is None:
        return None
    return {
        "id": str(report.id),
        "session_id": str(report.session_id),
        "rubric_scores": report.rubric_scores,
        "question_evaluations": report.question_evaluations,
        "annotated_transcript": report.annotated_transcript,
        "red_flags": report.red_flags,
        "areas_of_improvement": report.areas_of_improvement,
        "voice_delivery_metrics": report.voice_delivery_metrics,
        "closing_questions_grade": report.closing_questions_grade,
        "retake_comparison": report.retake_comparison,
        "created_at": report.created_at.isoformat(),
    }


def _voice_silence_error_event(message: str) -> ServerSentEvent:
    """Build a retryable 422 SSE error event for blank or unreadable voice submissions."""
    return ServerSentEvent(
        event="error",
        data=json.dumps({"status": 422, "retryable": True, "message": message}),
    )


async def _synthesize_voice_sse(
    text: str,
    persona: str,
    action_type: str | None = None,
    *,
    client: Any = None,
) -> ServerSentEvent | None:
    try:
        kwargs: dict[str, Any] = {"action_type": action_type}
        if client is not None:
            kwargs["client"] = client
        tts_res = await synthesize_speech(text, persona, **kwargs)
    except TTSSynthesisError as exc:
        logger.warning(
            "TTS synthesis unavailable (%s); falling back to captions: %s",
            exc.reason,
            exc,
        )
        return ServerSentEvent(
            event="tts_fallback",
            data=json.dumps({"reason": exc.reason, "enable_captions": True}),
        )
    except Exception as exc:
        logger.warning("TTS synthesis failed unexpectedly; falling back to captions: %s", exc)
        return ServerSentEvent(
            event="tts_fallback",
            data=json.dumps({"reason": "tts_unavailable", "enable_captions": True}),
        )

    if tts_res is None:
        return None

    return ServerSentEvent(
        event="tts_audio",
        data=json.dumps(
            {
                "audio_base64": tts_res.audio_base64,
                "mime_type": tts_res.mime_type,
            }
        ),
    )


@router.post("", response_model=SessionCreatedResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    payload: SessionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SessionCreatedResponse:
    resume_json: dict[str, Any] | None = None
    if payload.resume_id is not None:
        res = await db.execute(
            select(Resume).where(
                Resume.id == payload.resume_id,
                Resume.user_id == current_user.id,
            )
        )
        resume = res.scalar_one_or_none()
        if resume is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")
        resume_json = resume.parsed_json

    preset = PRESET_BY_ID.get(payload.preset_id) if payload.preset_id else None
    effective_topic = payload.topic or (preset.topic if preset else None)

    context_brief = await build_gap_analysis(
        resume_json=resume_json,
        jd_text=payload.jd_text,
        topic=effective_topic,
        custom_description=payload.custom_description,
    )
    target_role, title = await _generate_title_and_role(
        preset_id=payload.preset_id,
        topic=effective_topic,
        jd_text=payload.jd_text,
        custom_description=payload.custom_description,
        resume_json=resume_json,
        round_type=payload.round_type,
    )

    session = InterviewSession(
        user_id=current_user.id,
        preset_id=payload.preset_id,
        target_role=target_role,
        title=title,
        status="setup",
        modality=payload.modality,
        eval_mode=payload.eval_mode,
        round_type=payload.round_type,
        persona=payload.persona,
        company_style=payload.company_style,
        candidate_level=payload.candidate_level,
        target_level=payload.target_level,
        adaptive_difficulty=payload.adaptive_difficulty,
        length_preset=payload.length_preset,
        time_limit_sec=payload.time_limit_sec,
        think_time_sec=payload.think_time_sec,
        warmup_enabled=bool(payload.warmup_enabled),
        topic=effective_topic,
        jd_text=payload.jd_text,
        custom_description=payload.custom_description,
        resume_id=payload.resume_id,
        context_brief=context_brief,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)

    return SessionCreatedResponse(
        session_id=session.id,
        title=session.title,
        target_role=session.target_role,
        status=session.status,
    )


def _parse_date_bound(raw: str, *, end_of_day: bool) -> datetime:
    cleaned = raw.strip()
    if len(cleaned) == 10 and "T" not in cleaned and " " not in cleaned:
        try:
            d = date.fromisoformat(cleaned)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid date parameter '{raw}'. Expected YYYY-MM-DD or ISO datetime.",
            ) from exc
        bound_time = time(23, 59, 59, 999999) if end_of_day else time(0, 0, 0, 0)
        return datetime.combine(d, bound_time, tzinfo=UTC)

    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid datetime parameter '{raw}'.",
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _build_retake_title(parent_title: str, retake_type: str) -> str:
    base = parent_title
    for suffix in (" (Polish Retake)", " (Transfer Retake)", " (Micro-Drill)"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    label_map = {
        "polish": "Polish Retake",
        "transfer": "Transfer Retake",
        "micro_drill": "Micro-Drill",
    }
    return f"{base} ({label_map[retake_type]})"


@router.get("", response_model=SessionListResponse)
async def list_sessions(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    role: str | None = None,
    round_type: str | None = None,
    modality: str | None = None,
    eval_mode: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    date_from: str | None = None,
    date_to: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SessionListResponse:
    filters: list[Any] = [InterviewSession.user_id == current_user.id]
    if role and role.strip():
        filters.append(func.lower(InterviewSession.target_role) == role.strip().lower())
    if round_type and round_type.strip():
        filters.append(InterviewSession.round_type == round_type.strip())
    if modality and modality.strip():
        filters.append(InterviewSession.modality == modality.strip())
    if eval_mode and eval_mode.strip():
        filters.append(InterviewSession.eval_mode == eval_mode.strip())
    if status_filter and status_filter.strip():
        filters.append(InterviewSession.status == status_filter.strip())
    if date_from and date_from.strip():
        filters.append(
            InterviewSession.created_at >= _parse_date_bound(date_from, end_of_day=False)
        )
    if date_to and date_to.strip():
        filters.append(InterviewSession.created_at <= _parse_date_bound(date_to, end_of_day=True))

    count_stmt = select(func.count()).select_from(InterviewSession).where(*filters)
    total = int((await db.execute(count_stmt)).scalar_one())

    stmt = (
        select(InterviewSession)
        .where(*filters)
        .order_by(InterviewSession.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    items = list((await db.execute(stmt)).scalars().all())
    return SessionListResponse(
        items=[SessionSummaryResponse.model_validate(item) for item in items],
        total=total,
    )


@router.get("/{session_id}", response_model=SessionDetailResponse)
async def get_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SessionDetailResponse:
    session = await _get_owned_session(db, session_id, current_user.id, with_details=True)

    current_phase = "warmup" if session.warmup_enabled else "core"
    current_q_idx = -1 if session.warmup_enabled else 0
    current_diff = TARGET_LEVEL_RANK.get(session.target_level, 3)

    if session.turns:
        last_turn = session.turns[-1]
        current_phase = last_turn.phase
        current_q_idx = last_turn.question_index

    graph = getattr(request.app.state, "live_interview_graph", None)
    if graph is not None and session.status in ("in_progress", "paused"):
        try:
            snap = await graph.aget_state({"configurable": {"thread_id": f"session:{session.id}"}})
            if snap and snap.values:
                current_phase = str(snap.values.get("phase", current_phase))
                current_q_idx = int(snap.values.get("current_question_index", current_q_idx))
                current_diff = int(snap.values.get("current_difficulty_level", current_diff))
        except Exception as exc:
            logger.debug("Could not inspect live checkpoint for session %s: %s", session.id, exc)

    if session.status in ("completed", "partial", "evaluating", "failed"):
        current_phase = "finished"

    return SessionDetailResponse(
        id=session.id,
        parent_session_id=session.parent_session_id,
        retake_type=session.retake_type,
        preset_id=session.preset_id,
        target_role=session.target_role,
        title=session.title,
        status=session.status,
        modality=session.modality,
        eval_mode=session.eval_mode,
        round_type=session.round_type,
        persona=session.persona,
        company_style=session.company_style,
        candidate_level=session.candidate_level,
        target_level=session.target_level,
        stretch_role_coaching=is_stretch_role(session.candidate_level, session.target_level),
        adaptive_difficulty=session.adaptive_difficulty,
        current_difficulty_level=current_diff,
        current_phase=current_phase,
        current_question_index=current_q_idx,
        length_preset=session.length_preset,
        time_limit_sec=session.time_limit_sec,
        think_time_sec=session.think_time_sec,
        warmup_enabled=session.warmup_enabled,
        topic=session.topic,
        jd_text=session.jd_text,
        custom_description=session.custom_description,
        resume_id=session.resume_id,
        context_brief=session.context_brief,
        question_plan=session.question_plan,
        attempted_core_questions=session.attempted_core_questions,
        hints_used_count=session.hints_used_count,
        overall_score=session.overall_score,
        letter_grade=session.letter_grade,
        created_at=session.created_at,
        evaluating_started_at=session.evaluating_started_at,
        completed_at=session.completed_at,
        turns=[SessionTurnResponse.model_validate(t) for t in session.turns],
        report=_serialize_report(session.report),
    )


@router.post("/{session_id}/start")
async def start_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> EventSourceResponse:
    await _get_owned_session(db, session_id, current_user.id)

    lock = get_session_lock(session_id)
    await lock.acquire()
    try:
        session = await _get_owned_session(db, session_id, current_user.id, with_details=True)
        if session.status not in ("setup", "in_progress"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot start session in status '{session.status}'.",
            )
        if session.status == "in_progress" and not session.turns:
            # Allow recovery if checkpoint exists, else conflict
            pass
    except Exception:
        lock.release()
        raise

    graph = request.app.state.live_interview_graph
    tts_client = getattr(request.app.state, "tts_http_client", None)
    thread_config = {"configurable": {"thread_id": f"session:{session_id}"}}

    async def event_stream() -> AsyncIterator[ServerSentEvent]:
        try:
            async with async_session_maker() as stream_db:
                sess = await _get_owned_session(
                    stream_db, session_id, current_user.id, with_details=True
                )

                # Idempotent replay if already in_progress and turn 0 exists
                if sess.status == "in_progress" and sess.turns:
                    turn0 = sess.turns[0]
                    diff = TARGET_LEVEL_RANK.get(sess.target_level, 3)
                    snap = await graph.aget_state(thread_config)
                    if snap and snap.values:
                        diff = int(snap.values.get("current_difficulty_level", diff))
                    yield ServerSentEvent(
                        event="interviewer_text",
                        data=json.dumps(
                            {
                                "turn_index": turn0.turn_index,
                                "text": turn0.transcript,
                                "phase": turn0.phase,
                                "question_index": turn0.question_index,
                                "is_probe": turn0.action_type == "probe",
                            }
                        ),
                    )
                    if sess.modality == "voice":
                        tts_ev = await _synthesize_voice_sse(
                            turn0.transcript,
                            sess.persona,
                            turn0.action_type,
                            client=tts_client,
                        )
                        if tts_ev is not None:
                            yield tts_ev
                    yield ServerSentEvent(
                        event="done",
                        data=json.dumps(
                            {
                                "current_phase": turn0.phase,
                                "current_question_index": turn0.question_index,
                                "difficulty_level": diff,
                            }
                        ),
                    )
                    return

                snap = await graph.aget_state(thread_config)
                if snap and snap.values and snap.values.get("messages"):
                    result_state = snap.values
                else:
                    parent_plan: list[dict[str, Any]] | None = None
                    parent_attempted: int | None = None
                    micro_drill_notes: list[dict[str, Any]] | None = None
                    if sess.parent_session_id is not None:
                        parent_row = (
                            await stream_db.execute(
                                select(InterviewSession)
                                .where(
                                    InterviewSession.id == sess.parent_session_id,
                                    InterviewSession.user_id == current_user.id,
                                )
                                .options(selectinload(InterviewSession.report))
                            )
                        ).scalar_one_or_none()
                        if parent_row is not None:
                            parent_plan = list(parent_row.question_plan or [])
                            parent_attempted = int(parent_row.attempted_core_questions or 0)
                            if (
                                sess.retake_type == "micro_drill"
                                and parent_row.report is not None
                            ):
                                selected = [
                                    int(i)
                                    for i in (
                                        (sess.context_brief or {}).get("selected_question_indices")
                                        or []
                                    )
                                ]
                                by_q_eval = {
                                    int(qe["question_index"]): qe
                                    for qe in (parent_row.report.question_evaluations or [])
                                    if isinstance(qe, dict) and "question_index" in qe
                                }
                                micro_drill_notes = [
                                    {
                                        "question_index": idx,
                                        "question_text": str(
                                            by_q_eval[idx].get("question_text") or ""
                                        ),
                                        "score": float(by_q_eval[idx].get("score") or 0.0),
                                        "whats_missing": str(
                                            by_q_eval[idx].get("whats_missing") or ""
                                        ),
                                        "how_to_improve": str(
                                            by_q_eval[idx].get("how_to_improve") or ""
                                        ),
                                    }
                                    for idx in selected
                                    if idx in by_q_eval
                                ]

                    initial_diff = TARGET_LEVEL_RANK.get(sess.target_level, 3)
                    initial_state = {
                        "session_id": str(sess.id),
                        "modality": sess.modality,
                        "eval_mode": sess.eval_mode,
                        "round_type": sess.round_type,
                        "persona": sess.persona,
                        "company_style": sess.company_style,
                        "candidate_level": sess.candidate_level,
                        "target_level": sess.target_level,
                        "stretch_role_coaching": is_stretch_role(
                            sess.candidate_level, sess.target_level
                        ),
                        "adaptive_difficulty": sess.adaptive_difficulty,
                        "current_difficulty_level": initial_diff,
                        "phase": "warmup" if sess.warmup_enabled else "core",
                        "question_plan": [],
                        "current_question_index": -1 if sess.warmup_enabled else 0,
                        "current_probe_count": 0,
                        "current_clarify_count": 0,
                        "closing_questions_count": 0,
                        "attempted_core_questions": 0,
                        "current_core_question_attempted": False,
                        "hints_used_count": 0,
                        "context_brief": sess.context_brief or {},
                        "messages": [],
                        "latest_interviewer_reply": "",
                        "latest_coach_feedback": None,
                        "latest_turn_classification": None,
                        "latest_clarification_quality": None,
                        "latest_interviewer_action_type": None,
                        "pending_turn_input": None,
                        "ended_early": False,
                        "should_finalize_after_delivery": False,
                        "target_role": sess.target_role,
                        "length_preset": sess.length_preset,
                        "warmup_enabled": sess.warmup_enabled,
                        "topic": sess.topic,
                        "jd_text": sess.jd_text,
                        "custom_description": sess.custom_description,
                        "retake_type": sess.retake_type,
                        "parent_question_plan": parent_plan,
                        "parent_attempted_core_questions": parent_attempted,
                        "micro_drill_notes": micro_drill_notes,
                    }
                    try:
                        result_state = await graph.ainvoke(initial_state, config=thread_config)
                    except Exception as exc:
                        await stream_db.rollback()
                        rate_limited = is_rate_limit_error(exc)
                        logger.warning(
                            "Start session failed before DB commit for %s (rate_limited=%s): %s",
                            session_id,
                            rate_limited,
                            exc,
                        )
                        yield ServerSentEvent(
                            event="error",
                            data=json.dumps(
                                {
                                    "status": 503 if rate_limited else 500,
                                    "retryable": True,
                                    "message": (
                                        format_gemini_error_message(
                                            exc, "planning your interview"
                                        )
                                        if rate_limited
                                        else (
                                            "Could not initialize the interview plan. "
                                            "Please retry."
                                        )
                                    ),
                                }
                            ),
                        )
                        return

                msgs = result_state.get("messages") or []
                if not msgs:
                    raise RuntimeError("live_interview_graph did not produce an opening turn")

                existing_count = len(sess.turns)
                if existing_count < len(msgs):
                    _persist_new_messages(
                        stream_db, sess.id, existing_count, msgs[existing_count:]
                    )
                sess.question_plan = result_state.get("question_plan")
                sess.status = "in_progress"
                await stream_db.commit()

                first_msg = msgs[0]
                yield ServerSentEvent(
                    event="interviewer_text",
                    data=json.dumps(
                        {
                            "turn_index": 0,
                            "text": first_msg["content"],
                            "phase": first_msg["phase"],
                            "question_index": first_msg["question_index"],
                            "is_probe": first_msg.get("action_type") == "probe",
                        }
                    ),
                )
                if sess.modality == "voice":
                    tts_ev = await _synthesize_voice_sse(
                        first_msg["content"],
                        sess.persona,
                        first_msg.get("action_type"),
                        client=tts_client,
                    )
                    if tts_ev is not None:
                        yield tts_ev
                yield ServerSentEvent(
                    event="done",
                    data=json.dumps(
                        {
                            "current_phase": result_state["phase"],
                            "current_question_index": result_state["current_question_index"],
                            "difficulty_level": result_state["current_difficulty_level"],
                        }
                    ),
                )
        finally:
            lock.release()

    return EventSourceResponse(event_stream(), headers=_SSE_HEADERS)


@router.post("/{session_id}/turn")
async def submit_turn(
    session_id: uuid.UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    action_type: Annotated[TurnActionType, Form()],
    text: Annotated[str | None, Form()] = None,
    scratchpad_snapshot: Annotated[str | None, Form()] = None,
    timed_out: Annotated[bool, Form()] = False,
    audio: Annotated[UploadFile | None, File()] = None,
) -> EventSourceResponse:
    await _get_owned_session(db, session_id, current_user.id)

    lock = get_session_lock(session_id)
    if lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another turn is currently being processed for this session.",
        )

    await lock.acquire()
    try:
        session = await _get_owned_session(db, session_id, current_user.id)
        if session.status != "in_progress":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Session status is '{session.status}', expected 'in_progress'.",
            )
        if action_type == "hint" and session.eval_mode != "coach":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Hints are only available in Coach Mode.",
            )
        if session.modality == "text" and audio is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Audio uploads are not accepted in Text Mode.",
            )

        cleaned_text = (text or "").strip()
        cleaned_scratchpad = (
            scratchpad_snapshot if scratchpad_snapshot and scratchpad_snapshot.strip() else None
        )
        audio_bytes = await audio.read() if audio is not None else None
        audio_filename = audio.filename if audio is not None else None

        if (
            session.modality == "text"
            and action_type == "answer"
            and not timed_out
            and not cleaned_text
            and not cleaned_scratchpad
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Answer text cannot be empty.",
            )
        if (
            session.modality == "voice"
            and action_type == "answer"
            and not timed_out
            and not (audio_bytes and len(audio_bytes) > 0)
            and not cleaned_text
            and not cleaned_scratchpad
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Audio or text is required for an answer turn.",
            )
    except Exception:
        lock.release()
        raise

    graph = request.app.state.live_interview_graph
    tts_client = getattr(request.app.state, "tts_http_client", None)
    thread_config = {"configurable": {"thread_id": f"session:{session_id}"}}
    base_resume_payload = TurnResumePayload(
        text=cleaned_text,
        action_type=action_type,
        audio_path=None,
        duration_sec=None,
        scratchpad_snapshot=cleaned_scratchpad,
        timed_out=timed_out,
    ).model_dump()

    async def event_stream() -> AsyncIterator[ServerSentEvent]:
        try:
            async with async_session_maker() as stream_db:
                sess = await _get_owned_session(
                    stream_db, session_id, current_user.id, with_details=True
                )
                db_turn_count = len(sess.turns)

                snap = await graph.aget_state(thread_config)
                ckpt_values = snap.values if snap and snap.values else {}
                ckpt_msgs = ckpt_values.get("messages") or []

                # Lossless partial-turn crash recovery: reconcile checkpoint without re-running LLM
                is_recovery = (
                    len(ckpt_msgs) > db_turn_count
                    or ckpt_values.get("phase") == "finished"
                )
                if is_recovery:
                    result_state = ckpt_values
                    new_msgs = ckpt_msgs[db_turn_count:]
                else:
                    effective_payload = dict(base_resume_payload)
                    saved_audio_rel_path: str | None = None
                    try:
                        if (
                            sess.modality == "voice"
                            and action_type == "answer"
                            and audio_bytes
                            and len(audio_bytes) > 0
                        ):
                            audio_rel_path: str | None = None
                            duration_sec: float | None = None
                            try:
                                audio_rel_path, duration_sec = (
                                    await storage_provider.save_turn_audio(
                                        sess.id,
                                        db_turn_count,
                                        audio_bytes,
                                        filename=audio_filename,
                                    )
                                )
                                saved_audio_rel_path = audio_rel_path
                            except Exception as exc:
                                if (
                                    not timed_out
                                    and not cleaned_text
                                    and not cleaned_scratchpad
                                ):
                                    logger.warning(
                                        "Unreadable voice upload for session %s turn %d: %s",
                                        session_id,
                                        db_turn_count,
                                        exc,
                                    )
                                    await stream_db.rollback()
                                    yield _voice_silence_error_event(
                                        "Could not read audio from your recording. "
                                        "Speak clearly before clicking Done Speaking."
                                    )
                                    return
                                logger.warning(
                                    "Ignoring unreadable audio for session %s "
                                    "turn %d: %s",
                                    session_id,
                                    db_turn_count,
                                    exc,
                                )

                            effective_text = cleaned_text
                            if audio_rel_path is not None:
                                abs_audio = storage_provider.resolve_path(audio_rel_path)
                                custom_vocab = (sess.context_brief or {}).get("custom_vocab") or []
                                pass1_text = await transcribe_live(
                                    abs_audio, custom_vocab=custom_vocab
                                )
                                effective_text = (pass1_text or cleaned_text).strip()

                            if not timed_out and not effective_text and not cleaned_scratchpad:
                                await stream_db.rollback()
                                if saved_audio_rel_path is not None:
                                    storage_provider.delete_file(saved_audio_rel_path)
                                    saved_audio_rel_path = None
                                yield _voice_silence_error_event(
                                    "No speech was detected in your recording. "
                                    "Speak your answer (or share your scratchpad) "
                                    "before clicking Done Speaking."
                                )
                                return

                            effective_payload["text"] = effective_text
                            effective_payload["audio_path"] = audio_rel_path
                            effective_payload["duration_sec"] = duration_sec
                            yield ServerSentEvent(
                                event="transcript",
                                data=json.dumps(
                                    {
                                        "turn_index": db_turn_count,
                                        "text": effective_text,
                                    }
                                ),
                            )
                        elif sess.modality == "voice" and action_type == "answer":
                            yield ServerSentEvent(
                                event="transcript",
                                data=json.dumps(
                                    {
                                        "turn_index": db_turn_count,
                                        "text": cleaned_text,
                                    }
                                ),
                            )

                        pending_nodes = tuple(getattr(snap, "next", ()) or ())
                        if "evaluate_turn_and_route" in pending_nodes:
                            # Prior turn failed after await_candidate_turn checkpointed
                            # pending_turn_input; overwrite it instead of passing Command(resume)
                            # which LangGraph ignores outside interrupt().
                            await graph.aupdate_state(
                                thread_config,
                                {"pending_turn_input": effective_payload},
                                as_node="await_candidate_turn",
                            )
                            result_state = await graph.ainvoke(None, config=thread_config)
                        else:
                            result_state = await graph.ainvoke(
                                Command(resume=effective_payload),
                                config=thread_config,
                            )
                    except Exception as exc:
                        await stream_db.rollback()
                        if saved_audio_rel_path is not None:
                            storage_provider.delete_file(saved_audio_rel_path)
                        rate_limited = is_rate_limit_error(exc)
                        logger.warning(
                            "Live turn aborted before DB mutation for session %s "
                            "(rate_limited=%s): %s",
                            session_id,
                            rate_limited,
                            exc,
                        )
                        yield ServerSentEvent(
                            event="error",
                            data=json.dumps(
                                {
                                    "status": 503 if rate_limited else 500,
                                    "retryable": True,
                                    "message": (
                                        format_gemini_error_message(exc, "processing your turn")
                                        if rate_limited
                                        else "Temporary interviewer error. Please retry your turn."
                                    ),
                                }
                            ),
                        )
                        return
                    all_msgs = result_state.get("messages") or []
                    new_msgs = all_msgs[db_turn_count:]

                persisted = _persist_new_messages(stream_db, sess.id, db_turn_count, new_msgs)

                if is_recovery and sess.modality == "voice":
                    for turn_idx, msg in persisted:
                        if msg.get("role") == "candidate":
                            yield ServerSentEvent(
                                event="transcript",
                                data=json.dumps(
                                    {
                                        "turn_index": turn_idx,
                                        "text": msg["content"],
                                    }
                                ),
                            )

                sess.attempted_core_questions = int(
                    result_state.get("attempted_core_questions") or 0
                )
                sess.hints_used_count = int(result_state.get("hints_used_count") or 0)
                if result_state.get("question_plan") is not None:
                    sess.question_plan = result_state["question_plan"]

                session_ended_payload: dict[str, Any] | None = None
                if result_state.get("phase") == "finished":
                    final_status, has_report = _apply_finish_status(
                        sess, sess.attempted_core_questions
                    )
                    session_ended_payload = {
                        "status": final_status,
                        "has_report": has_report,
                    }

                await stream_db.commit()

                if session_ended_payload is not None and session_ended_payload["has_report"]:
                    evaluation_bus.reset_session(sess.id)
                    background_tasks.add_task(
                        run_post_interview_evaluation,
                        sess.id,
                        bool(result_state.get("ended_early")),
                    )

                # Stream coach feedback (Coach Mode only)
                coach_fb = result_state.get("latest_coach_feedback")
                if sess.eval_mode == "coach" and coach_fb:
                    yield ServerSentEvent(
                        event="coach_feedback",
                        data=json.dumps({"feedback": coach_fb}),
                    )

                # Emit interviewer_text + unary TTS only when a new interviewer message was appended
                # (strictly never on end_early)
                last_interviewer_msg: dict[str, Any] | None = None
                if not (action_type == "end_early" or result_state.get("ended_early")):
                    for turn_idx, msg in persisted:
                        if msg.get("role") == "interviewer":
                            last_interviewer_msg = msg
                            yield ServerSentEvent(
                                event="interviewer_text",
                                data=json.dumps(
                                    {
                                        "turn_index": turn_idx,
                                        "text": msg["content"],
                                        "phase": msg["phase"],
                                        "question_index": msg["question_index"],
                                        "is_probe": msg.get("action_type") == "probe",
                                    }
                                ),
                            )

                    if sess.modality == "voice" and last_interviewer_msg is not None:
                        tts_ev = await _synthesize_voice_sse(
                            last_interviewer_msg["content"],
                            sess.persona,
                            last_interviewer_msg.get("action_type"),
                            client=tts_client,
                        )
                        if tts_ev is not None:
                            yield tts_ev

                if session_ended_payload is not None:
                    yield ServerSentEvent(
                        event="session_ended",
                        data=json.dumps(session_ended_payload),
                    )

                yield ServerSentEvent(
                    event="done",
                    data=json.dumps(
                        {
                            "current_phase": result_state["phase"],
                            "current_question_index": result_state["current_question_index"],
                            "difficulty_level": result_state["current_difficulty_level"],
                        }
                    ),
                )
        finally:
            lock.release()

    return EventSourceResponse(
        event_stream(),
        headers=_SSE_HEADERS,
        background=background_tasks,
    )


@router.post("/{session_id}/pause", response_model=PauseResponse)
async def pause_session(
    session_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PauseResponse:
    session = await _get_owned_session(db, session_id, current_user.id)
    if session.status == "paused":
        return PauseResponse(status="paused")
    if session.status != "in_progress":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot pause session in status '{session.status}'.",
        )
    session.status = "paused"
    await db.commit()
    return PauseResponse(status="paused")


@router.post("/{session_id}/resume", response_model=ResumeSessionResponse)
async def resume_session(
    session_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ResumeSessionResponse:
    session = await _get_owned_session(db, session_id, current_user.id, with_details=True)
    if session.status not in ("paused", "in_progress"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot resume session in status '{session.status}'.",
        )
    if session.status == "paused":
        session.status = "in_progress"
        await db.commit()

    last_interviewer = next(
        (t for t in reversed(session.turns) if t.speaker == "interviewer"),
        None,
    )
    last_turn_payload = (
        LastInterviewerTurn(
            turn_index=last_interviewer.turn_index,
            phase=last_interviewer.phase,
            question_index=last_interviewer.question_index,
            action_type=last_interviewer.action_type,
            transcript=last_interviewer.transcript,
        )
        if last_interviewer is not None
        else None
    )
    return ResumeSessionResponse(status="in_progress", last_interviewer_turn=last_turn_payload)


@router.get("/{session_id}/evaluation-stream")
async def stream_evaluation_progress(
    session_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> EventSourceResponse:
    session = await _get_owned_session(db, session_id, current_user.id, with_details=True)

    if session.status in ("completed", "partial") and session.report is not None:

        async def completed_stream() -> AsyncIterator[ServerSentEvent]:
            yield ServerSentEvent(
                event="complete",
                data=json.dumps(
                    {
                        "session_id": str(session.id),
                        "overall_score": session.overall_score,
                        "letter_grade": session.letter_grade,
                    }
                ),
            )

        return EventSourceResponse(completed_stream(), headers=_SSE_HEADERS, ping=0)

    if session.status == "failed" or (session.status == "partial" and session.report is None):
        err_msg = (
            "Interview ended before any core questions were answered, so no report was generated."
            if session.status == "partial"
            else "Evaluation failed. Please retry evaluation."
        )

        async def error_stream() -> AsyncIterator[ServerSentEvent]:
            yield ServerSentEvent(
                event="error",
                data=json.dumps({"message": err_msg}),
            )

        return EventSourceResponse(error_stream(), headers=_SSE_HEADERS, ping=0)

    if session.status != "evaluating":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Evaluation is not active for session in status '{session.status}'.",
        )

    async def progress_stream() -> AsyncIterator[ServerSentEvent]:
        history, queue = evaluation_bus.subscribe(session_id)
        try:
            for ev_name, ev_data in history:
                yield ServerSentEvent(event=ev_name, data=json.dumps(ev_data))
                if ev_name in ("complete", "error"):
                    return

            while True:
                try:
                    ev_name, ev_data = await asyncio.wait_for(
                        queue.get(),
                        timeout=sse_module.KEEPALIVE_INTERVAL_SEC,
                    )
                except TimeoutError:
                    yield ServerSentEvent(comment="keepalive")
                    continue
                yield ServerSentEvent(event=ev_name, data=json.dumps(ev_data))
                if ev_name in ("complete", "error"):
                    break
        finally:
            evaluation_bus.unsubscribe(session_id, queue)

    return EventSourceResponse(progress_stream(), headers=_SSE_HEADERS, ping=0)


@router.post(
    "/{session_id}/retry-evaluation",
    response_model=RetryEvaluationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_evaluation(
    session_id: uuid.UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RetryEvaluationResponse:
    session = await _get_owned_session(db, session_id, current_user.id, with_details=True)

    if session.status == "partial" and session.attempted_core_questions == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cannot evaluate a session with zero attempted core questions.",
        )

    if session.status not in ("failed",) and not (
        session.status == "partial" and session.report is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot retry evaluation when session status is '{session.status}'.",
        )

    ended_early = False
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if checkpointer is not None:
        ckpt_tuple = await checkpointer.aget_tuple(
            {"configurable": {"thread_id": f"session:{session.id}"}}
        )
        if ckpt_tuple is not None and ckpt_tuple.checkpoint:
            channel_vals = ckpt_tuple.checkpoint.get("channel_values") or {}
            ended_early = bool(channel_vals.get("ended_early", False))

    session.status = "evaluating"
    session.evaluating_started_at = datetime.now(UTC)
    await db.commit()

    evaluation_bus.reset_session(session.id)
    background_tasks.add_task(run_post_interview_evaluation, session.id, ended_early)
    return RetryEvaluationResponse(status="evaluating")


@router.post(
    "/{session_id}/retake",
    response_model=SessionCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_retake_session(
    session_id: uuid.UUID,
    payload: RetakeCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SessionCreatedResponse:
    parent = await _get_owned_session(db, session_id, current_user.id, with_details=True)

    if (
        parent.status not in ("completed", "partial")
        or parent.report is None
        or parent.attempted_core_questions < 1
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Retakes require a completed or partial parent session with a saved report "
                "and at least one attempted core question."
            ),
        )

    if payload.retake_type in ("polish", "transfer") and parent.retake_type == "micro_drill":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Polish and Transfer retakes cannot be created from a micro-drill session.",
        )

    child_context = dict(parent.context_brief or {})
    child_context.pop("selected_question_indices", None)

    if payload.retake_type == "polish":
        adaptive_difficulty = False
        length_preset = parent.length_preset
        warmup_enabled = parent.warmup_enabled
    elif payload.retake_type == "transfer":
        adaptive_difficulty = parent.adaptive_difficulty
        length_preset = parent.length_preset
        warmup_enabled = parent.warmup_enabled
    else:
        raw_indices = payload.question_indices
        if not raw_indices or not (1 <= len(raw_indices) <= 2):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="micro_drill requires 1 or 2 valid question_indices.",
            )
        if len(set(raw_indices)) != len(raw_indices):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="question_indices must be distinct.",
            )

        plan_indices = {
            int(item.get("index", pos))
            for pos, item in enumerate(parent.question_plan or [])
            if isinstance(item, dict)
        }
        evaluated_indices = {
            int(qe["question_index"])
            for qe in (parent.report.question_evaluations or [])
            if isinstance(qe, dict) and "question_index" in qe
        }
        for idx in raw_indices:
            if not (0 <= idx < parent.attempted_core_questions):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Question index {idx} is out of bounds for parent "
                        f"attempted_core_questions={parent.attempted_core_questions}."
                    ),
                )
            if idx not in plan_indices or idx not in evaluated_indices:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Question index {idx} does not have a saved evaluation in parent.",
                )

        adaptive_difficulty = False
        length_preset = None
        warmup_enabled = False
        child_context["selected_question_indices"] = list(raw_indices)

    child = InterviewSession(
        user_id=current_user.id,
        parent_session_id=parent.id,
        retake_type=payload.retake_type,
        preset_id=parent.preset_id,
        target_role=parent.target_role,
        title=_build_retake_title(parent.title, payload.retake_type),
        status="setup",
        modality=parent.modality,
        eval_mode=parent.eval_mode,
        round_type=parent.round_type,
        persona=parent.persona,
        company_style=parent.company_style,
        candidate_level=parent.candidate_level,
        target_level=parent.target_level,
        adaptive_difficulty=adaptive_difficulty,
        length_preset=length_preset,
        time_limit_sec=parent.time_limit_sec,
        think_time_sec=parent.think_time_sec,
        warmup_enabled=warmup_enabled,
        topic=parent.topic,
        jd_text=parent.jd_text,
        custom_description=parent.custom_description,
        resume_id=parent.resume_id,
        context_brief=child_context,
    )
    db.add(child)
    await db.commit()
    await db.refresh(child)

    return SessionCreatedResponse(
        session_id=child.id,
        title=child.title,
        target_role=child.target_role,
        status=child.status,
    )


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    session = await _get_owned_session(db, session_id, current_user.id)

    lock = _session_locks.get(session_id)
    if lock is not None and lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete session while a turn is being processed.",
        )

    await db.delete(session)
    await db.commit()

    storage_provider.delete_session_dir(session_id)
    evaluation_bus.reset_session(session_id)
    _session_locks.pop(session_id, None)

    checkpointer = getattr(request.app.state, "checkpointer", None)
    if checkpointer is not None:
        await checkpointer.adelete_thread(f"session:{session_id}")

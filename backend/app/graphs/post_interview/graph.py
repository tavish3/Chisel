import logging
import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.sse import evaluation_bus
from app.db.models import InterviewSession
from app.db.session import async_session_maker
from app.graphs.post_interview.nodes import (
    audio_delivery_analysis,
    own_voice_rewriter,
    red_flag_detector,
    retake_diff_and_synthesize,
    rubric_evidence_grader,
    transcript_annotator,
)
from app.graphs.post_interview.state import PostInterviewState
from app.services.presets import is_stretch_role

logger = logging.getLogger(__name__)


def build_post_interview_graph() -> Any:
    """Compile post_interview_graph: audio -> [4 parallel] -> retake_diff_and_synthesize."""
    builder = StateGraph(PostInterviewState)
    builder.add_node("audio_delivery_analysis", audio_delivery_analysis)
    builder.add_node("rubric_evidence_grader", rubric_evidence_grader)
    builder.add_node("own_voice_rewriter", own_voice_rewriter)
    builder.add_node("transcript_annotator", transcript_annotator)
    builder.add_node("red_flag_detector", red_flag_detector)
    builder.add_node("retake_diff_and_synthesize", retake_diff_and_synthesize)

    builder.add_edge(START, "audio_delivery_analysis")

    for specialist in (
        "rubric_evidence_grader",
        "own_voice_rewriter",
        "transcript_annotator",
        "red_flag_detector",
    ):
        builder.add_edge("audio_delivery_analysis", specialist)
        builder.add_edge(specialist, "retake_diff_and_synthesize")

    builder.add_edge("retake_diff_and_synthesize", END)
    return builder.compile()


post_interview_graph = build_post_interview_graph()


def _serialize_turns(session: InterviewSession) -> list[dict[str, Any]]:
    ordered = sorted(session.turns, key=lambda t: t.turn_index)
    return [
        {
            "turn_index": t.turn_index,
            "phase": t.phase,
            "question_index": t.question_index,
            "speaker": t.speaker,
            "action_type": t.action_type,
            "transcript": t.transcript,
            "word_timestamps": t.word_timestamps,
            "audio_path": t.audio_path,
            "duration_sec": t.duration_sec,
            "scratchpad_snapshot": t.scratchpad_snapshot,
            "timed_out": t.timed_out,
            "clarification_quality": t.clarification_quality,
        }
        for t in ordered
    ]


async def run_post_interview_evaluation(
    session_id: uuid.UUID,
    ended_early: bool = False,
) -> None:
    """Run post_interview_graph in BackgroundTasks and handle unhandled failures cleanly."""
    session_id_str = str(session_id)
    try:
        async with async_session_maker() as db:
            sess = (
                await db.execute(
                    select(InterviewSession)
                    .where(InterviewSession.id == session_id)
                    .options(selectinload(InterviewSession.turns))
                )
            ).scalar_one_or_none()
            if sess is None:
                logger.warning(
                    "Post-interview evaluation skipped: session %s not found",
                    session_id,
                )
                return

            initial_state: PostInterviewState = {
                "session_id": session_id_str,
                "user_id": str(sess.user_id),
                "ended_early": ended_early,
                "modality": sess.modality,  # type: ignore[typeddict-item]
                "eval_mode": sess.eval_mode,  # type: ignore[typeddict-item]
                "round_type": sess.round_type,
                "persona": sess.persona,
                "company_style": sess.company_style,
                "candidate_level": sess.candidate_level,
                "target_level": sess.target_level,
                "stretch_role_coaching": is_stretch_role(sess.candidate_level, sess.target_level),
                "target_role": sess.target_role,
                "parent_session_id": str(sess.parent_session_id)
                if sess.parent_session_id
                else None,
                "retake_type": sess.retake_type,
                "context_brief": sess.context_brief or {},
                "question_plan": list(sess.question_plan or []),
                "attempted_core_questions": int(sess.attempted_core_questions or 0),
                "turns": _serialize_turns(sess),
            }

        await post_interview_graph.ainvoke(initial_state)
    except Exception as exc:
        logger.exception("Post-interview evaluation failed for session %s: %s", session_id, exc)
        try:
            async with async_session_maker() as err_db:
                err_sess = (
                    await err_db.execute(
                        select(InterviewSession).where(InterviewSession.id == session_id)
                    )
                ).scalar_one_or_none()
                if err_sess is not None:
                    err_sess.status = "failed"
                    await err_db.commit()
        except Exception:
            logger.exception("Could not mark session %s as failed", session_id)
        evaluation_bus.publish(
            session_id_str,
            "error",
            {"message": "Evaluation failed. Please retry evaluation."},
        )

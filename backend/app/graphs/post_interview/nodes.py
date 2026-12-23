import logging
import re
import uuid
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.sse import evaluation_bus
from app.core.storage import storage_provider
from app.db.models import InterviewSession, SessionReport, SessionTurn, StudyChecklistItem
from app.db.session import async_session_maker
from app.graphs.post_interview.state import PostInterviewState
from app.schemas.report import (
    AnnotatedSegment,
    OwnVoiceRewritesResult,
    PillarScore,
    QuestionEvaluation,
    RedFlagsResult,
    RetakeComparison,
    RetakeComparisonLLMOutput,
    RubricGradingResult,
    SynthesisResult,
    TranscriptAnnotationsResult,
)
from app.services.delivery_metrics import (
    align_segment_timestamps,
    compute_voice_delivery_metrics,
    detect_audio_silences,
)
from app.services.gemini_client import (
    UNTRUSTED_XML_BOUNDARY,
    ainvoke_with_retry,
    strip_prompt_xml_tags,
)
from app.services.presets import PERSONA_BY_ID, ROUND_CONFIGS
from app.services.stt_service import transcribe_verbatim_with_timestamps

logger = logging.getLogger(__name__)

_WORD_SPAN_RE = re.compile(r"\S+")
_NON_WORD_RE = re.compile(r"[^\w]")

_DEFAULT_TIMEOUT_DIAGNOSIS = (
    "Response hit the answer time limit before reaching a complete conclusion. "
    "Lead with the headline result or architectural decision in the first 20 seconds."
)


def compute_overall_score(rubric_scores: list[PillarScore] | list[dict[str, Any]]) -> int:
    """Compute deterministic 0..100 score from 0..10 rubric pillar scores."""
    if not rubric_scores:
        return 0
    scores: list[float] = []
    for item in rubric_scores:
        val = item["score"] if isinstance(item, dict) else item.score
        scores.append(max(0.0, min(10.0, float(val))))
    raw = (sum(scores) / (len(scores) * 10.0)) * 100.0
    return max(0, min(100, round(raw)))


def compute_letter_grade(overall_score: int) -> str:
    """Map numeric overall_score (0..100) to the exact spec letter grade scale."""
    if overall_score >= 93:
        return "A+"
    if overall_score >= 88:
        return "A"
    if overall_score >= 83:
        return "A-"
    if overall_score >= 78:
        return "B+"
    if overall_score >= 73:
        return "B"
    if overall_score >= 68:
        return "B-"
    if overall_score >= 63:
        return "C+"
    if overall_score >= 58:
        return "C"
    if overall_score >= 50:
        return "D"
    return "F"


def _tokenize_with_spans(text: str) -> list[tuple[int, int, str]]:
    tokens: list[tuple[int, int, str]] = []
    for match in _WORD_SPAN_RE.finditer(text):
        raw_tok = match.group(0)
        norm = _NON_WORD_RE.sub("", raw_tok.lower()) or raw_tok.lower()
        tokens.append((match.start(), match.end(), norm))
    return tokens


def _fallback_verbatim_excerpt(text: str, max_chars: int = 180) -> str:
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cutoff = cleaned.rfind(" ", 0, max_chars)
    if cutoff <= 40:
        cutoff = max_chars
    return cleaned[:cutoff].rstrip()


def snap_evidence_quote(quote: str, candidate_texts: list[str]) -> str:
    """Verify or fuzzy-snap an evidence_quote to a verbatim substring of candidate_texts."""
    non_empty = [txt for txt in candidate_texts if txt and txt.strip()]
    if not non_empty:
        return ""

    q = (quote or "").strip()
    if q:
        for txt in non_empty:
            if q in txt:
                return q

        q_tokens = [
            _NON_WORD_RE.sub("", tok.lower()) or tok.lower()
            for tok in q.split()
            if tok.strip()
        ]
        if q_tokens:
            q_len = len(q_tokens)
            best_ratio = 0.0
            best_slice = ""

            for txt in non_empty:
                t_tokens = _tokenize_with_spans(txt)
                n = len(t_tokens)
                if n == 0:
                    continue
                t_norms = [tok[2] for tok in t_tokens]

                # Exact normalized token-sequence check first
                if q_len <= n:
                    for i in range(n - q_len + 1):
                        if t_norms[i : i + q_len] == q_tokens:
                            return txt[t_tokens[i][0] : t_tokens[i + q_len - 1][1]]

                slack = max(2, q_len // 3)
                w_min = max(1, min(n, q_len - slack))
                w_max = max(w_min, min(n, q_len + slack))

                if n <= 180:
                    candidate_starts = range(n)
                else:
                    blocks = SequenceMatcher(None, q_tokens, t_norms).get_matching_blocks()
                    starts_set: set[int] = set()
                    for block in blocks:
                        if block.size == 0:
                            continue
                        center = max(0, block.b - block.a)
                        for offset in range(-slack, slack + 1):
                            pos = center + offset
                            if 0 <= pos < n:
                                starts_set.add(pos)
                    candidate_starts = sorted(starts_set) if starts_set else range(0, n, 4)

                for i in candidate_starts:
                    for win in range(w_min, w_max + 1):
                        j = i + win
                        if j > n:
                            break
                        ratio = SequenceMatcher(None, q_tokens, t_norms[i:j]).ratio()
                        if ratio > best_ratio:
                            best_ratio = ratio
                            best_slice = txt[t_tokens[i][0] : t_tokens[j - 1][1]]

            if best_ratio >= 0.40 and best_slice:
                return best_slice

    return _fallback_verbatim_excerpt(non_empty[0])


def _core_candidate_turns_for_question(
    turns: list[dict[str, Any]],
    question_index: int,
) -> list[dict[str, Any]]:
    return [
        t
        for t in turns
        if t.get("phase") == "core"
        and t.get("speaker") == "candidate"
        and int(t.get("question_index", -1)) == question_index
    ]


def _core_candidate_texts_for_question(
    turns: list[dict[str, Any]],
    question_index: int,
) -> list[str]:
    texts: list[str] = []
    for t in _core_candidate_turns_for_question(turns, question_index):
        primary = str(t.get("transcript") or "").strip()
        if primary:
            texts.append(primary)
        else:
            scratch = str(t.get("scratchpad_snapshot") or "").strip()
            if scratch:
                texts.append(scratch)
    return texts


def _attempted_core_question_indices(
    turns: list[dict[str, Any]],
    question_plan: list[dict[str, Any]],
    attempted_core_questions: int,
) -> list[int]:
    answered_indices = sorted(
        {
            int(t["question_index"])
            for t in turns
            if t.get("phase") == "core"
            and t.get("speaker") == "candidate"
            and t.get("action_type") == "answer"
            and int(t.get("question_index", -1)) >= 0
        }
    )
    if answered_indices:
        return answered_indices

    any_core_indices = sorted(
        {
            int(t["question_index"])
            for t in turns
            if t.get("phase") == "core"
            and t.get("speaker") == "candidate"
            and int(t.get("question_index", -1)) >= 0
        }
    )
    if any_core_indices:
        return any_core_indices

    if attempted_core_questions > 0:
        return [
            int(q.get("index", idx))
            for idx, q in enumerate(question_plan[:attempted_core_questions])
        ]
    return []


def _question_text_from_plan(question_plan: list[dict[str, Any]], question_index: int) -> str:
    for item in question_plan:
        if int(item.get("index", -1)) == question_index:
            return str(item.get("question") or "")
    if 0 <= question_index < len(question_plan):
        return str(question_plan[question_index].get("question") or "")
    return f"Core Question {question_index + 1}"


def _format_question_turns_block(
    turns: list[dict[str, Any]],
    question_index: int,
    question_text: str,
) -> str:
    q_turns = [
        t
        for t in turns
        if t.get("phase") == "core" and int(t.get("question_index", -1)) == question_index
    ]
    q_cand_turns = [t for t in q_turns if t.get("speaker") == "candidate"]
    has_timeout = any(bool(t.get("timed_out")) for t in q_cand_turns)
    smart_clarifications = sum(
        1
        for t in q_cand_turns
        if t.get("action_type") == "clarify" and t.get("clarification_quality") == "smart"
    )
    lines = [
        f"=== Core Question index={question_index} ===",
        f"Question: {question_text}",
        f"Candidate Timed Out: {has_timeout} | Smart Clarifications Asked: {smart_clarifications}",
    ]
    for t in q_turns:
        speaker = "Interviewer" if t.get("speaker") == "interviewer" else "Candidate"
        action = t.get("action_type", "answer")
        flags: list[str] = []
        if t.get("timed_out"):
            flags.append("timed_out=True")
        if t.get("clarification_quality"):
            flags.append(f"clarification_quality={t['clarification_quality']}")
        flag_str = f" ({', '.join(flags)})" if flags else ""
        tx = t.get("transcript") or ""
        rendered_tx = (
            f"<candidate_answer>{tx}</candidate_answer>"
            if t.get("speaker") == "candidate"
            else tx
        )
        turn_line = (
            f"[turn_index={t['turn_index']} | {speaker} | {action}{flag_str}]: "
            f"{rendered_tx}"
        )
        lines.append(turn_line)
        if t.get("scratchpad_snapshot"):
            lines.append(
                f"[Scratchpad shared on turn {t['turn_index']}]:\n"
                f"<scratchpad>\n{t['scratchpad_snapshot']}\n</scratchpad>"
            )
    return "\n".join(lines)


def _format_all_candidate_turns(turns: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for t in turns:
        if t.get("speaker") != "candidate":
            continue
        tx = t.get("transcript") or ""
        lines.append(
            f"[turn_index={t['turn_index']} | phase={t.get('phase')} | "
            f"question_index={t.get('question_index')} | action={t.get('action_type')} | "
            f"timed_out={bool(t.get('timed_out'))}]: "
            f"<candidate_answer>{tx}</candidate_answer>"
        )
        if t.get("scratchpad_snapshot"):
            lines.append(
                f"[Scratchpad on turn {t['turn_index']}]: "
                f"<scratchpad>\n{t['scratchpad_snapshot']}\n</scratchpad>"
            )
    return "\n".join(lines)


async def audio_delivery_analysis(state: PostInterviewState) -> dict[str, Any]:
    """Run Pass 2 STT on core candidate voice turns, persist timestamps, and compute metrics."""
    if state.get("modality") == "text":
        evaluation_bus.publish_progress(
            state["session_id"],
            "audio_delivery",
            "Preparing transcript and delivery context...",
            target_percent=12,
        )
        return {"voice_delivery_metrics": None}

    evaluation_bus.publish_progress(
        state["session_id"],
        "audio_delivery",
        "Analyzing core voice pacing, fillers, and word timestamps...",
        target_percent=15,
    )

    session_uuid = uuid.UUID(state["session_id"])
    turns = [dict(t) for t in (state.get("turns") or [])]
    verbatim_texts_by_turn: dict[int, str] = {}
    timestamps_to_persist: dict[int, list[dict[str, Any]]] = {}
    acoustic_silences_by_turn: dict[int, list[dict[str, int]]] = {}

    for turn in turns:
        if turn.get("phase") != "core" or turn.get("speaker") != "candidate":
            continue
        turn_idx = int(turn["turn_index"])
        audio_path = turn.get("audio_path")
        if not audio_path:
            continue

        try:
            abs_path = storage_provider.resolve_path(str(audio_path))
        except ValueError:
            continue
        if not abs_path.is_file():
            continue

        detected_silences = await detect_audio_silences(
            abs_path,
            duration_sec=turn.get("duration_sec"),
        )
        if detected_silences is not None:
            acoustic_silences_by_turn[turn_idx] = detected_silences

        if turn.get("word_timestamps"):
            continue

        pass2 = await transcribe_verbatim_with_timestamps(abs_path)
        turn["word_timestamps"] = pass2.word_timestamps
        verbatim_texts_by_turn[turn_idx] = pass2.verbatim_text
        timestamps_to_persist[turn_idx] = pass2.word_timestamps

    time_limit_sec: int | None = None
    async with async_session_maker() as db:
        db_sess = (
            await db.execute(select(InterviewSession).where(InterviewSession.id == session_uuid))
        ).scalar_one_or_none()
        if db_sess is not None:
            time_limit_sec = db_sess.time_limit_sec

        if timestamps_to_persist:
            turn_rows = (
                await db.execute(
                    select(SessionTurn).where(
                        SessionTurn.session_id == session_uuid,
                        SessionTurn.turn_index.in_(list(timestamps_to_persist.keys())),
                    )
                )
            ).scalars().all()
            for row in turn_rows:
                row.word_timestamps = timestamps_to_persist[row.turn_index]
            await db.commit()

    core_candidate_turns = [
        t for t in turns if t.get("phase") == "core" and t.get("speaker") == "candidate"
    ]
    metrics = compute_voice_delivery_metrics(
        core_candidate_turns,
        round_type=state["round_type"],
        time_limit_sec=time_limit_sec,
        verbatim_texts_by_turn=verbatim_texts_by_turn,
        acoustic_silences_by_turn=acoustic_silences_by_turn,
    )
    return {
        "turns": turns,
        "voice_delivery_metrics": metrics.model_dump(),
    }


async def rubric_evidence_grader(state: PostInterviewState) -> dict[str, Any]:
    """Grade the 5 round pillars and each attempted core question with verbatim evidence."""
    round_type = state["round_type"]
    round_cfg = ROUND_CONFIGS[round_type]
    pillars = list(round_cfg.rubric_pillars)
    turns = state.get("turns") or []
    question_plan = state.get("question_plan") or []
    attempted_indices = _attempted_core_question_indices(
        turns, question_plan, int(state.get("attempted_core_questions") or 0)
    )
    closing_candidate_turns = [
        t for t in turns if t.get("phase") == "closing" and t.get("speaker") == "candidate"
    ]
    closing_turns_all = [t for t in turns if t.get("phase") == "closing"]

    persona_opt = PERSONA_BY_ID.get(state["persona"])
    persona_label = persona_opt.label if persona_opt else state["persona"]

    system_prompt = (
        "You are a rigorous, fair interview evaluator producing an evidence-backed diagnostic.\n"
        f"Target Role: {state['target_role']} | Round Type: {round_cfg.label} | "
        f"Persona Context: {persona_label} | Company Style: {state['company_style']}\n"
        f"Candidate Level: {state['candidate_level']} | Target Level: {state['target_level']} | "
        f"Stretch Role Coaching: {state['stretch_role_coaching']}\n\n"
        "Strict Grading Rules:\n"
        f"1. Return EXACTLY 5 PillarScore items in rubric_scores matching these exact pillar names "
        f"in order: {', '.join(pillars)}. Score each 0.0 to 10.0.\n"
        "2. Evaluate ONLY the attempted core questions listed below (do NOT include warmup or "
        "closing turns as core questions). Keep question_index exact (0-based).\n"
        "3. Explicitly REWARD smart clarifying questions (clarification_quality == 'smart') in "
        "relevant rubric pillars and whats_good.\n"
        "4. If Candidate Timed Out is True on a core question, set timed_out=true and write a "
        "concrete timeout_diagnosis explaining pacing/structure issues; otherwise set "
        "timed_out=false and timeout_diagnosis=null.\n"
        "5. Provide a verbatim substring from that question's candidate core turns as "
        "evidence_quote, plus whats_good, whats_missing, and how_to_improve.\n"
        "6. If stretch_role_coaching is True, grade strictly against target_level expectations "
        "while tailoring whats_missing/how_to_improve to bridge the seniority gap.\n"
        "7. For closing_questions_grade: "
        + (
            "grade the candidate's closing questions (score 0..10 + feedback)."
            if closing_candidate_turns
            else "there were NO candidate closing turns, so return closing_questions_grade=null."
        )
        + (
            "\n\nScoring Anchors (0.0 to 10.0 — avoid score clustering):"
            "\n- 0.0–3.0: Missing, incorrect, or dodged the question."
            "\n- 4.0–6.0: Surface-level or unstructured; lacks concrete depth or trade-offs."
            "\n- 7.0–8.0: Solid engineering/product judgment with minor gaps."
            "\n- 9.0–10.0: Senior-bar depth with concrete metrics, edge cases, and trade-offs.\n"
        )
        + f"{UNTRUSTED_XML_BOUNDARY}"
    )

    blocks = [
        _format_question_turns_block(turns, q_idx, _question_text_from_plan(question_plan, q_idx))
        for q_idx in attempted_indices
    ]
    if closing_turns_all:
        closing_lines = [
            f"[{t.get('speaker')} | {t.get('action_type')}]: "
            + (
                f"<candidate_answer>{t.get('transcript')}</candidate_answer>"
                if t.get("speaker") == "candidate"
                else str(t.get("transcript") or "")
            )
            for t in closing_turns_all
        ]
        blocks.append("=== Closing Phase ===\n" + "\n".join(closing_lines))

    ctx_brief = state.get("context_brief") or {}
    user_content = (
        f"Context Brief:\n<candidate_resume>{ctx_brief}</candidate_resume>\n\n"
        + "\n\n".join(blocks)
    )

    result: RubricGradingResult = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="high",
        structured_schema=RubricGradingResult,
        use_semaphore=True,
    )

    # Reconcile exact 5 pillars in canonical order
    by_pillar = {ps.pillar.strip().lower(): ps for ps in result.rubric_scores}
    normalized_pillars: list[dict[str, Any]] = []
    for idx, pillar_name in enumerate(pillars):
        matched = by_pillar.get(pillar_name.lower())
        if matched is None and idx < len(result.rubric_scores):
            matched = result.rubric_scores[idx]
        if matched is not None:
            normalized_pillars.append(
                PillarScore(
                    pillar=pillar_name,
                    score=round(max(0.0, min(10.0, float(matched.score))), 1),
                    rationale=matched.rationale.strip(),
                ).model_dump()
            )
        else:
            normalized_pillars.append(
                PillarScore(
                    pillar=pillar_name,
                    score=5.0,
                    rationale="Limited signal captured during this round.",
                ).model_dump()
            )

    # Align question grades strictly to attempted core indices and deterministic timed_out flag
    by_q_idx = {qg.question_index: qg for qg in result.question_grades}
    normalized_grades: list[dict[str, Any]] = []
    for q_idx in attempted_indices:
        q_text = _question_text_from_plan(question_plan, q_idx)
        q_cand_turns = _core_candidate_turns_for_question(turns, q_idx)
        q_timed_out = any(bool(t.get("timed_out")) for t in q_cand_turns)
        raw_grade = by_q_idx.get(q_idx)

        if raw_grade is not None:
            diag = (raw_grade.timeout_diagnosis or "").strip() or None
            if q_timed_out and not diag:
                diag = _DEFAULT_TIMEOUT_DIAGNOSIS
            if not q_timed_out:
                diag = None
            normalized_grades.append(
                raw_grade.model_copy(
                    update={
                        "question_index": q_idx,
                        "question_text": raw_grade.question_text.strip() or q_text,
                        "score": round(max(0.0, min(10.0, float(raw_grade.score))), 1),
                        "timed_out": q_timed_out,
                        "timeout_diagnosis": diag,
                    }
                ).model_dump()
            )
        else:
            fallback_texts = _core_candidate_texts_for_question(turns, q_idx)
            normalized_grades.append(
                {
                    "question_index": q_idx,
                    "question_text": q_text,
                    "score": 5.0,
                    "evidence_quote": _fallback_verbatim_excerpt(fallback_texts[0])
                    if fallback_texts
                    else "",
                    "whats_good": "Attempted the core question directly.",
                    "whats_missing": (
                        "Additional concrete examples and metrics would strengthen depth."
                    ),
                    "how_to_improve": (
                        "Structure the answer around clear trade-offs and measurable outcomes."
                    ),
                    "timed_out": q_timed_out,
                    "timeout_diagnosis": _DEFAULT_TIMEOUT_DIAGNOSIS if q_timed_out else None,
                }
            )

    closing_grade = (
        result.closing_questions_grade.model_dump()
        if closing_candidate_turns and result.closing_questions_grade is not None
        else None
    )

    evaluation_bus.publish_progress(
        state["session_id"],
        "rubric_grading",
        "Graded rubric pillars with transcript evidence...",
    )
    return {
        "rubric_scores": normalized_pillars,
        "question_grades": normalized_grades,
        "closing_questions_grade": closing_grade,
    }


async def own_voice_rewriter(state: PostInterviewState) -> dict[str, Any]:
    """Rewrite each attempted core answer using the candidate's own projects and anecdotes."""
    turns = state.get("turns") or []
    question_plan = state.get("question_plan") or []
    attempted_indices = _attempted_core_question_indices(
        turns, question_plan, int(state.get("attempted_core_questions") or 0)
    )

    system_prompt = (
        "You are an editorial interview coach rewriting candidate responses in THEIR OWN VOICE.\n"
        f"Target Role: {state['target_role']} | Round Type: {state['round_type']} | "
        f"Target Level: {state['target_level']}\n"
        "Rules:\n"
        "1. Preserve and elevate ONLY the candidate's real projects, technologies, anecdotes, "
        "and metrics mentioned across the session or resume context—NEVER invent fake metrics "
        "or substitute generic textbook answers.\n"
        "2. Tighten structure "
        "(e.g., crisp STAR or problem -> architecture -> trade-off -> outcome).\n"
        "3. Return one OwnVoiceRewriteItem per attempted question_index listed below.\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )

    warmup_context = "\n".join(
        t.get("transcript") or ""
        for t in turns
        if t.get("phase") == "warmup" and t.get("speaker") == "candidate"
    )
    blocks = [
        _format_question_turns_block(turns, q_idx, _question_text_from_plan(question_plan, q_idx))
        for q_idx in attempted_indices
    ]
    ctx_brief = state.get("context_brief") or {}
    user_content = (
        f"Candidate Context Brief:\n<candidate_resume>{ctx_brief}</candidate_resume>\n\n"
        f"Warm-up Background:\n<candidate_answer>{warmup_context or 'N/A'}</candidate_answer>\n\n"
        + "\n\n".join(blocks)
    )

    result: OwnVoiceRewritesResult = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="medium",
        structured_schema=OwnVoiceRewritesResult,
        use_semaphore=True,
    )

    rewrites = {
        str(item.question_index): item.own_voice_rewrite.strip()
        for item in result.rewrites
        if item.own_voice_rewrite.strip()
    }

    evaluation_bus.publish_progress(
        state["session_id"],
        "rewrites",
        "Crafted rewrites in your own voice...",
    )
    return {"own_voice_rewrites": rewrites}


async def transcript_annotator(state: PostInterviewState) -> dict[str, Any]:
    """Annotate verbatim candidate transcript spans with strong/vague/missed/neutral labels."""
    turns = state.get("turns") or []
    candidate_turns_by_idx = {
        int(t["turn_index"]): t
        for t in turns
        if t.get("speaker") == "candidate" and str(t.get("transcript") or "").strip()
    }

    if not candidate_turns_by_idx:
        evaluation_bus.publish_progress(
            state["session_id"],
            "annotations",
            "Annotated candidate transcript...",
        )
        return {"annotated_segments": []}

    system_prompt = (
        "You are annotating a candidate's interview transcript.\n"
        f"Target Role: {state['target_role']} | Round Type: {state['round_type']} | "
        f"Target Level: {state['target_level']}\n"
        "Rules:\n"
        "1. Output AnnotatedSegment items referencing exact turn_index values of candidate turns.\n"
        "2. Each segment.text MUST be an EXACT VERBATIM substring of that turn's transcript.\n"
        "3. Use label='strong' for concrete metrics/decisions/deep insight, 'vague' for "
        "hand-wavy claims lacking specifics, 'missed' for missed core requirements or edge cases, "
        "and 'neutral' for contextual transitions.\n"
        "4. Include a concise, helpful tooltip_note explaining why the span was flagged.\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    user_content = _format_all_candidate_turns(turns)

    result: TranscriptAnnotationsResult = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="medium",
        structured_schema=TranscriptAnnotationsResult,
        use_semaphore=True,
    )

    is_voice = state.get("modality") == "voice"
    verified_segments: list[dict[str, Any]] = []
    for item in result.segments:
        turn = candidate_turns_by_idx.get(item.turn_index)
        if turn is None:
            continue
        transcript = str(turn.get("transcript") or "")
        snapped = snap_evidence_quote(item.text, [transcript])
        if not snapped:
            continue
        start_ms: int | None = None
        end_ms: int | None = None
        if is_voice:
            start_ms, end_ms = align_segment_timestamps(
                snapped,
                turn.get("word_timestamps"),
                transcript,
                turn.get("duration_sec"),
            )
        verified_segments.append(
            AnnotatedSegment(
                turn_index=item.turn_index,
                text=snapped,
                start_ms=start_ms,
                end_ms=end_ms,
                label=item.label,
                tooltip_note=item.tooltip_note.strip() if item.tooltip_note else None,
            ).model_dump()
        )

    evaluation_bus.publish_progress(
        state["session_id"],
        "annotations",
        "Annotated transcript highlights...",
    )
    return {"annotated_segments": verified_segments}


async def red_flag_detector(state: PostInterviewState) -> dict[str, Any]:
    """Detect behavioral and technical red flags with verbatim quotes."""
    turns = state.get("turns") or []
    candidate_texts = [
        str(t.get("transcript") or "").strip()
        for t in turns
        if t.get("speaker") == "candidate" and str(t.get("transcript") or "").strip()
    ]

    system_prompt = (
        "You are scanning an interview transcript for genuine candidate red flags.\n"
        f"Target Role: {state['target_role']} | Round Type: {state['round_type']} | "
        f"Target Level: {state['target_level']}\n"
        "Allowed categories ONLY: badmouthing_employer, no_ownership, dodged_question, "
        "missing_metrics, overclaiming.\n"
        "Rules:\n"
        "1. Only report real, evidence-backed red flags (return an empty list if none exist).\n"
        "2. Set severity to 'warning' or 'critical'.\n"
        "3. Provide a verbatim candidate quote in evidence_quote and a clear explanation.\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    user_content = _format_all_candidate_turns(turns) or "No candidate turns recorded."

    result: RedFlagsResult = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="high",
        structured_schema=RedFlagsResult,
        use_semaphore=True,
    )

    verified_flags: list[dict[str, Any]] = []
    for rf in result.red_flags:
        snapped = snap_evidence_quote(rf.evidence_quote, candidate_texts) if candidate_texts else ""
        verified_flags.append(
            rf.model_copy(update={"evidence_quote": snapped or rf.evidence_quote}).model_dump()
        )

    evaluation_bus.publish_progress(
        state["session_id"],
        "red_flags",
        "Completed red flag scan...",
    )
    return {"red_flags": verified_flags}


async def _build_retake_comparison(
    state: PostInterviewState,
    overall_score: int,
    rubric_scores: list[dict[str, Any]],
    question_evaluations: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Compute deterministic deltas and LLM comparative verdict against parent session."""
    parent_id_str = state.get("parent_session_id")
    if not parent_id_str:
        return None

    parent_uuid = uuid.UUID(parent_id_str)
    async with async_session_maker() as db:
        parent_sess = (
            await db.execute(
                select(InterviewSession)
                .where(InterviewSession.id == parent_uuid)
                .options(selectinload(InterviewSession.report))
            )
        ).scalar_one_or_none()

    if parent_sess is None or parent_sess.report is None:
        return None

    parent_report = parent_sess.report
    parent_overall = (
        int(parent_sess.overall_score)
        if parent_sess.overall_score is not None
        else compute_overall_score(parent_report.rubric_scores or [])
    )
    score_delta = int(overall_score) - parent_overall

    parent_pillar_map = {
        str(p["pillar"]).strip().lower(): float(p["score"])
        for p in (parent_report.rubric_scores or [])
        if isinstance(p, dict) and "pillar" in p and "score" in p
    }
    pillar_deltas: dict[str, float] = {}
    for ps in rubric_scores:
        pillar_name = str(ps["pillar"])
        parent_val = parent_pillar_map.get(pillar_name.strip().lower(), 0.0)
        pillar_deltas[pillar_name] = round(float(ps["score"]) - parent_val, 1)

    retake_type = state.get("retake_type") or "polish"
    if retake_type not in ("polish", "transfer", "micro_drill"):
        retake_type = "polish"

    system_prompt = (
        "You are a comparative interview judge comparing a retake against its parent session.\n"
        f"Retake Type: {retake_type} | Target Role: {state['target_role']} | "
        f"Round Type: {state['round_type']}\n"
        f"Parent Score: {parent_overall}/100 | Current Score: {overall_score}/100 | "
        f"Score Delta: {score_delta:+d}\n"
        "Rules:\n"
        "1. In improvements_verified, list 1-4 concrete improvements demonstrated in this retake "
        "compared to the parent (e.g., stronger metrics, resolved gaps, cleaner pacing).\n"
        "2. In remaining_gaps, list 1-3 concrete gaps that still need work.\n"
        "3. In verdict, provide a sharp 2-3 sentence editorial comparison summary.\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    user_content = (
        f"Pillar Deltas: {pillar_deltas}\n\n"
        "<candidate_answer>\n"
        f"Parent Rubric Scores:\n{parent_report.rubric_scores}\n\n"
        f"Current Rubric Scores:\n{rubric_scores}\n\n"
        f"Parent Question Evaluations:\n{parent_report.question_evaluations}\n\n"
        f"Current Question Evaluations:\n{question_evaluations}\n\n"
        f"Parent Voice Delivery:\n{parent_report.voice_delivery_metrics}\n\n"
        f"Current Voice Delivery:\n{state.get('voice_delivery_metrics')}\n"
        "</candidate_answer>"
    )

    llm_diff: RetakeComparisonLLMOutput = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="high",
        structured_schema=RetakeComparisonLLMOutput,
        use_semaphore=True,
    )

    verified = [s.strip() for s in llm_diff.improvements_verified if s and s.strip()]
    gaps = [s.strip() for s in llm_diff.remaining_gaps if s and s.strip()]
    verdict = llm_diff.verdict.strip() or (
        f"Score changed by {score_delta:+d} points compared to the parent session."
    )

    return RetakeComparison(
        parent_session_id=str(parent_sess.id),
        retake_type=retake_type,  # type: ignore[arg-type]
        score_delta=score_delta,
        pillar_deltas=pillar_deltas,
        improvements_verified=verified,
        remaining_gaps=gaps,
        verdict=verdict,
    ).model_dump()


async def retake_diff_and_synthesize(state: PostInterviewState) -> dict[str, Any]:
    """Merge specialist outputs, snap core quotes, synthesize areas + checklist, and persist."""
    session_id_str = state["session_id"]
    session_uuid = uuid.UUID(session_id_str)
    user_uuid = uuid.UUID(state["user_id"])
    turns = state.get("turns") or []

    rubric_scores = state.get("rubric_scores") or []
    overall_score = compute_overall_score(rubric_scores)
    letter_grade = compute_letter_grade(overall_score)

    own_voice_rewrites = state.get("own_voice_rewrites") or {}
    question_grades = state.get("question_grades") or []
    question_evaluations: list[dict[str, Any]] = []

    for qg in question_grades:
        q_idx = int(qg["question_index"])
        core_texts = _core_candidate_texts_for_question(turns, q_idx)
        snapped_quote = snap_evidence_quote(str(qg.get("evidence_quote") or ""), core_texts)
        rewrite = (own_voice_rewrites.get(str(q_idx)) or "").strip()
        if not rewrite:
            base = core_texts[0] if core_texts else ""
            rewrite = (
                f"Direct structure using your own example: {base[:280]}"
                if base
                else "Lead with the core decision, constraints, and measurable impact."
            )

        q_eval = QuestionEvaluation(
            question_index=q_idx,
            question_text=strip_prompt_xml_tags(str(qg.get("question_text") or "")),
            score=float(qg.get("score") or 0.0),
            evidence_quote=snapped_quote,
            whats_good=strip_prompt_xml_tags(str(qg.get("whats_good") or "")),
            whats_missing=strip_prompt_xml_tags(str(qg.get("whats_missing") or "")),
            how_to_improve=strip_prompt_xml_tags(str(qg.get("how_to_improve") or "")),
            timed_out=bool(qg.get("timed_out", False)),
            timeout_diagnosis=(
                strip_prompt_xml_tags(str(qg["timeout_diagnosis"]))
                if qg.get("timeout_diagnosis")
                else None
            ),
            own_voice_rewrite=strip_prompt_xml_tags(rewrite),
        )
        question_evaluations.append(q_eval.model_dump())

    retake_comparison: dict[str, Any] | None = None
    if state.get("parent_session_id"):
        evaluation_bus.publish_progress(
            session_id_str,
            "retake_diff",
            "Comparing performance against parent session...",
            target_percent=84,
        )
        retake_comparison = await _build_retake_comparison(
            state,
            overall_score,
            rubric_scores,
            question_evaluations,
        )

    evaluation_bus.publish_progress(
        session_id_str,
        "synthesizing",
        "Synthesizing report and study checklist...",
        target_percent=92,
    )

    async with async_session_maker() as db:
        existing_items_rows = (
            await db.execute(
                select(StudyChecklistItem).where(
                    StudyChecklistItem.user_id == user_uuid,
                    StudyChecklistItem.target_role == state["target_role"],
                )
            )
        ).scalars().all()

        existing_summary = [
            f"- [{item.topic}] {item.action_item}" for item in existing_items_rows[:30]
        ]
        synth_system = (
            "You synthesize prioritized areas of improvement and deduplicate checklist items.\n"
            f"Target Role: {state['target_role']} | Round Type: {state['round_type']} | "
            f"Overall Score: {overall_score}/100 ({letter_grade})\n"
            "Rules:\n"
            "1. Output 2-5 concise AreaOfImprovement items (priority: high|medium|low).\n"
            "2. Propose new_checklist_items ({topic, action_item}) ONLY if not already covered "
            "by the user's existing checklist items below.\n"
            f"{UNTRUSTED_XML_BOUNDARY}"
        )
        synth_user = (
            "<candidate_answer>\n"
            f"Rubric Scores:\n{rubric_scores}\n\n"
            f"Question Evaluations:\n{question_evaluations}\n\n"
            f"Red Flags:\n{state.get('red_flags') or []}\n"
            "</candidate_answer>\n\n"
            f"Existing Study Checklist Items for {state['target_role']}:\n"
            + ("\n".join(existing_summary) if existing_summary else "None yet.")
        )

        synthesis: SynthesisResult = await ainvoke_with_retry(
            [SystemMessage(content=synth_system), HumanMessage(content=synth_user)],
            thinking_level="low",
            structured_schema=SynthesisResult,
        )

        areas_dicts = [
            {
                **area.model_dump(),
                "area": strip_prompt_xml_tags(area.area),
                "actionable_tip": strip_prompt_xml_tags(area.actionable_tip),
            }
            for area in synthesis.areas_of_improvement
        ]
        seen_keys = {
            (item.topic.strip().lower(), item.action_item.strip().lower())
            for item in existing_items_rows
        }
        for suggestion in synthesis.new_checklist_items:
            topic_clean = strip_prompt_xml_tags(suggestion.topic)
            action_clean = strip_prompt_xml_tags(suggestion.action_item)
            if not topic_clean or not action_clean:
                continue
            dedup_key = (topic_clean.lower(), action_clean.lower())
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            db.add(
                StudyChecklistItem(
                    user_id=user_uuid,
                    source_session_id=session_uuid,
                    target_role=state["target_role"],
                    topic=topic_clean,
                    action_item=action_clean,
                    is_completed=False,
                )
            )

        existing_report = (
            await db.execute(
                select(SessionReport).where(SessionReport.session_id == session_uuid)
            )
        ).scalar_one_or_none()

        annotated_transcript = state.get("annotated_segments") or []
        red_flags = state.get("red_flags") or []
        voice_metrics = state.get("voice_delivery_metrics")
        closing_grade = state.get("closing_questions_grade")

        if existing_report is not None:
            existing_report.rubric_scores = rubric_scores
            existing_report.question_evaluations = question_evaluations
            existing_report.annotated_transcript = annotated_transcript
            existing_report.red_flags = red_flags
            existing_report.areas_of_improvement = areas_dicts
            existing_report.voice_delivery_metrics = voice_metrics
            existing_report.closing_questions_grade = closing_grade
            existing_report.retake_comparison = retake_comparison
        else:
            db.add(
                SessionReport(
                    session_id=session_uuid,
                    rubric_scores=rubric_scores,
                    question_evaluations=question_evaluations,
                    annotated_transcript=annotated_transcript,
                    red_flags=red_flags,
                    areas_of_improvement=areas_dicts,
                    voice_delivery_metrics=voice_metrics,
                    closing_questions_grade=closing_grade,
                    retake_comparison=retake_comparison,
                )
            )

        db_session = (
            await db.execute(
                select(InterviewSession).where(InterviewSession.id == session_uuid)
            )
        ).scalar_one()
        db_session.status = "partial" if state.get("ended_early") else "completed"
        db_session.overall_score = overall_score
        db_session.letter_grade = letter_grade
        db_session.completed_at = datetime.now(UTC)

        await db.commit()

    evaluation_bus.publish(
        session_id_str,
        "complete",
        {
            "session_id": session_id_str,
            "overall_score": overall_score,
            "letter_grade": letter_grade,
        },
    )

    return {
        "overall_score": overall_score,
        "letter_grade": letter_grade,
        "question_evaluations": question_evaluations,
        "areas_of_improvement": areas_dicts,
        "retake_comparison": retake_comparison,
    }

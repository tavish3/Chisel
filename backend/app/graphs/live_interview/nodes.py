import logging
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import interrupt

from app.graphs.live_interview.state import (
    ClosingTurnDecision,
    LiveInterviewState,
    SessionPlanOutput,
    TurnDecision,
)
from app.services.gemini_client import (
    UNTRUSTED_XML_BOUNDARY,
    FlashLiteThinkingLevel,
    ainvoke_with_retry,
    strip_prompt_xml_tags,
)
from app.services.presets import LENGTH_PRESETS, PERSONA_BY_ID, ROUND_CONFIGS

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"```[A-Za-z0-9_+-]*\n?|```")
_BOLD_ASTERISK_RE = re.compile(r"\*\*(.+?)\*\*")
_BOLD_UNDER_RE = re.compile(r"__(.+?)__")
_HEADING_PREFIX_RE = re.compile(r"(?m)^#{1,6}\s+")
_BULLET_PREFIX_RE = re.compile(r"(?m)^\s*[-*]\s+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def _sanitize_tts_text(text: str) -> str:
    """Strip prompt XML tags, markdown syntax, and bold markers before TTS or UI display."""
    cleaned = strip_prompt_xml_tags(text or "")
    cleaned = _CODE_FENCE_RE.sub("", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = _BOLD_ASTERISK_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_UNDER_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("**", "")
    cleaned = _HEADING_PREFIX_RE.sub("", cleaned)
    cleaned = _BULLET_PREFIX_RE.sub("", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    return cleaned.strip()


def _sanitize_coach_feedback(feedback: Any) -> str | None:
    """Strip leaked prompt XML wrapper tags from Coach Mode feedback notes."""
    if not feedback:
        return None
    cleaned = strip_prompt_xml_tags(str(feedback))
    return cleaned or None


def _coach_feedback_rule(eval_mode: str) -> str:
    if eval_mode != "coach":
        return "Evaluation Mode: exam (set coach_feedback to null).\n"
    return (
        "Evaluation Mode: coach. Write coach_feedback directly TO the candidate in second "
        "person ('you'/'your') as a concise 1-2 sentence tip on what worked or how to improve "
        "their response (even if their message was off-topic, vague, or nonsensical). "
        "NEVER refer to 'the candidate' in third person, and NEVER write instructions, "
        "reminders, or stage directions for the interviewer (e.g., never say 'redirect them' "
        "or 'keep the tone professional').\n"
    )

_TTS_HYGIENE_RULE = (
    "Never emit raw file paths, URLs, markdown syntax, bullet points, or code blocks/syntax "
    "in interviewer_reply. Keep replies natural, concise, and spoken-friendly."
)

_PERSONA_INSTRUCTIONS = {
    "friendly_peer": "Warm, encouraging senior peer. Supportive tone, collaborative probes.",
    "skeptical_hiring_manager": (
        "Direct, mildly skeptical hiring manager. Probes assumptions, ownership, and rigor."
    ),
    "startup_founder": (
        "Crisp, fast-paced startup founder. Values pragmatism, speed, and product ownership."
    ),
    "bar_raiser": (
        "Calm, authoritative bar raiser. Tests deep principles, scale, and honest self-reflection."
    ),
}

_TIMEOUT_TRANSITIONS = {
    "friendly_peer": "No worries at all — we are short on time, so let's keep moving.",
    "skeptical_hiring_manager": (
        "Let's pause there to stay on schedule and cover the remaining ground."
    ),
    "startup_founder": "We're at time on that one, so let's jump straight into the next area.",
    "bar_raiser": "Thank you — to respect our time budget, let's transition to the next topic.",
}

_CLARIFY_LIMIT_REPLIES = {
    "friendly_peer": (
        "I want to make sure we leave enough time for your answer — let's use what we have "
        "discussed so far and go ahead with your best approach."
    ),
    "skeptical_hiring_manager": (
        "We've covered the clarifications for this question. Please make reasonable assumptions "
        "and walk me through your best answer now."
    ),
    "startup_founder": (
        "Let's lock in assumptions there — assume standard constraints and give me your best "
        "answer now."
    ),
    "bar_raiser": (
        "We've reached the clarification limit for this question. Please state your assumptions "
        "and proceed with your answer."
    ),
}

_CLOSING_INVITE_DEFAULT = (
    "That wraps up my core questions for today. Before we finish, what questions do you have "
    "for me about the role, team, or engineering culture?"
)


def current_question_text(state: LiveInterviewState) -> str:
    """Return the active question/probe text safely across all phases (Decision #6).

    - When phase == 'core' and current_probe_count > 0: returns the latest active interviewer
      'probe' message so rephrase/hint/evaluation target the active probe, not the base question.
    - When phase == 'core' and current_probe_count == 0: returns question_plan[idx]['question'].
    - When phase != 'core' (warmup/closing): returns the latest interviewer 'question' message
      (falling back to latest_interviewer_reply), avoiding question_plan[-1] and prior hints.
    """
    messages = state.get("messages") or []
    if state.get("phase") == "core":
        if (state.get("current_probe_count") or 0) > 0:
            for msg in reversed(messages):
                if msg.get("role") == "interviewer" and msg.get("action_type") == "probe":
                    return str(msg.get("content") or "")
        plan = state.get("question_plan") or []
        idx = state.get("current_question_index", 0)
        if isinstance(idx, int) and 0 <= idx < len(plan):
            return str(plan[idx].get("question") or "")

    for msg in reversed(messages):
        if msg.get("role") == "interviewer" and msg.get("action_type") == "question":
            return str(msg.get("content") or "")
    return str(state.get("latest_interviewer_reply") or "")


def _persona_label(persona_id: str) -> str:
    opt = PERSONA_BY_ID.get(persona_id)
    return opt.label if opt else persona_id


def _format_recent_history(messages: list[dict], limit: int = 8) -> str:
    lines: list[str] = []
    for msg in messages[-limit:]:
        action = msg.get("action_type", "")
        content = (msg.get("content") or "").strip()
        if msg.get("role") == "interviewer":
            lines.append(f"[Interviewer | {msg.get('phase')}/{action}]: {content}")
        else:
            line = (
                f"[Candidate | {msg.get('phase')}/{action}]: "
                f"<candidate_answer>{content}</candidate_answer>"
            )
            scratch = str(msg.get("scratchpad_snapshot") or "").strip()
            if scratch:
                line += f"\n[Shared Scratchpad]:\n<scratchpad>{scratch[:1500]}</scratchpad>"
            lines.append(line)
    return "\n".join(lines)


def _extract_response_text(resp: Any) -> str:
    content = getattr(resp, "content", resp)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return " ".join(parts).strip()
    return str(content).strip()


def _warmup_prompt(persona: str, target_role: str) -> str:
    role_phrase = target_role or "this role"
    if persona == "startup_founder":
        return (
            f"Thanks for joining today. Before we dive into {role_phrase} scenarios, "
            "give me a quick two-minute overview of your background and what drew you here."
        )
    if persona == "skeptical_hiring_manager":
        return (
            f"Welcome. Before we get into the core {role_phrase} questions, could you walk me "
            "through your recent experience and why you are targeting this role?"
        )
    return (
        f"Welcome, and glad you're here! Before we begin our {role_phrase} questions, "
        "tell me a little about yourself and what excites you about this role."
    )


def _opening_greeting(persona: str, first_question: str) -> str:
    if persona == "startup_founder":
        return f"Great to meet you — let's jump right in. {first_question}"
    if persona == "skeptical_hiring_manager":
        return f"Thanks for joining. Let's start with our first question. {first_question}"
    return f"Welcome! Let's get started with our first question. {first_question}"


async def plan_session(state: LiveInterviewState) -> dict[str, Any]:
    """Generate the 0-based core question_plan and initialize warmup/core state."""
    retake_type = state.get("retake_type")
    adaptive = bool(state.get("adaptive_difficulty", True))
    warmup_enabled = bool(state.get("warmup_enabled", False))

    if retake_type in ("polish", "micro_drill"):
        adaptive = False
    if retake_type == "micro_drill":
        warmup_enabled = False

    parent_plan = state.get("parent_question_plan") or []
    context_brief = state.get("context_brief") or {}
    target_role = state.get("target_role") or "General Role"
    round_type = state.get("round_type") or "technical"
    persona = state.get("persona") or "friendly_peer"
    company_style = state.get("company_style") or "none"
    candidate_level = state.get("candidate_level") or "mid"
    target_level = state.get("target_level") or "mid"
    stretch = bool(state.get("stretch_role_coaching", False))
    diff_level = int(state.get("current_difficulty_level") or 3)

    question_plan: list[dict] = []

    if retake_type == "polish" and parent_plan:
        limit = state.get("parent_attempted_core_questions")
        source_plan = (
            parent_plan[:limit]
            if isinstance(limit, int) and limit > 0
            else parent_plan
        )
        for i, item in enumerate(source_plan):
            question_plan.append(
                {
                    "index": i,
                    "question": str(item.get("question") or ""),
                    "competency": str(item.get("competency") or round_type),
                    "target_depth": int(item.get("target_depth") or diff_level),
                }
            )
    elif retake_type == "micro_drill" and parent_plan:
        raw_selected = [int(idx) for idx in (context_brief.get("selected_question_indices") or [])]
        by_idx = {
            int(q.get("index", pos)): q
            for pos, q in enumerate(parent_plan)
        }
        filtered = [by_idx[idx] for idx in raw_selected if idx in by_idx]
        if not filtered:
            filtered = parent_plan[:2]
        for i, item in enumerate(filtered):
            question_plan.append(
                {
                    "index": i,
                    "question": str(item.get("question") or ""),
                    "competency": str(item.get("competency") or round_type),
                    "target_depth": int(item.get("target_depth") or diff_level),
                }
            )
    else:
        length_preset = state.get("length_preset") or "standard_30m"
        preset_cfg = LENGTH_PRESETS.get(length_preset)
        target_count = preset_cfg.question_count if preset_cfg else 6
        round_cfg = ROUND_CONFIGS.get(round_type)
        pillars = ", ".join(round_cfg.rubric_pillars) if round_cfg else round_type

        excluded_questions = (
            [str(q.get("question") or "") for q in parent_plan]
            if retake_type == "transfer" and parent_plan
            else []
        )

        system_prompt = (
            "You are an expert technical/career interview planner designing a structured mock "
            "interview plan.\n"
            f"Persona: {_persona_label(persona)} — {_PERSONA_INSTRUCTIONS.get(persona, '')}\n"
            f"Round Type: {round_type} (Rubric pillars: {pillars})\n"
            f"Company Style: {company_style}\n"
            f"Target Role: {target_role}\n"
            f"Candidate Level: {candidate_level} -> Target Level: {target_level} "
            f"(Default Depth: {diff_level}/5, Stretch Role: {stretch})\n"
            f"{_TTS_HYGIENE_RULE}\n"
            f"{UNTRUSTED_XML_BOUNDARY}\n"
            f"Generate EXACTLY {target_count} distinct, crisp, realistic interview questions "
            "ordered from foundational/contextual to deeper trade-offs."
        )
        user_parts = [
            f"<interview_topic>{state.get('topic') or 'N/A'}</interview_topic>",
            f"<job_description>{(state.get('jd_text') or 'N/A')[:3500]}</job_description>",
            f"<custom_description>{state.get('custom_description') or 'N/A'}</custom_description>",
            f"<candidate_resume>{context_brief}</candidate_resume>",
        ]
        if excluded_questions:
            excluded_list = "\n".join(f"- {q}" for q in excluded_questions)
            user_parts.append(
                "Transfer Retake — DO NOT repeat or closely paraphrase these prior questions:\n"
                f"<prior_questions>\n{excluded_list}\n</prior_questions>"
            )

        plan_result: SessionPlanOutput = await ainvoke_with_retry(
            [SystemMessage(content=system_prompt), HumanMessage(content="\n\n".join(user_parts))],
            thinking_level="medium",
            structured_schema=SessionPlanOutput,
        )

        for i, q in enumerate(plan_result.questions[:target_count]):
            question_plan.append(
                {
                    "index": i,
                    "question": _sanitize_tts_text(q.question) or q.question.strip(),
                    "competency": q.competency.strip(),
                    "target_depth": max(1, min(5, int(q.target_depth))),
                }
            )
        while len(question_plan) < target_count:
            idx = len(question_plan)
            question_plan.append(
                {
                    "index": idx,
                    "question": (
                        f"Tell me about a challenging {target_role} decision you made and how you "
                        "evaluated the trade-offs."
                    ),
                    "competency": round_cfg.rubric_pillars[idx % len(round_cfg.rubric_pillars)]
                    if round_cfg
                    else "Problem Solving",
                    "target_depth": max(1, min(5, diff_level)),
                }
            )

    initial_phase = "warmup" if warmup_enabled else "core"
    initial_q_idx = -1 if warmup_enabled else 0

    if warmup_enabled:
        opening_reply = _warmup_prompt(persona, target_role)
    elif retake_type == "micro_drill":
        opening_reply = (
            "Welcome back for a focused micro-drill. Let's sharpen your answer on this "
            f"question: {question_plan[0]['question']}"
        )
    else:
        opening_reply = _opening_greeting(persona, question_plan[0]["question"])

    return {
        "adaptive_difficulty": adaptive,
        "phase": initial_phase,
        "question_plan": question_plan,
        "current_question_index": initial_q_idx,
        "current_probe_count": 0,
        "current_clarify_count": 0,
        "closing_questions_count": 0,
        "attempted_core_questions": 0,
        "current_core_question_attempted": False,
        "hints_used_count": 0,
        "messages": list(state.get("messages") or []),
        "latest_interviewer_reply": opening_reply,
        "latest_coach_feedback": None,
        "latest_turn_classification": None,
        "latest_clarification_quality": None,
        "latest_interviewer_action_type": "question",
        "pending_turn_input": None,
        "ended_early": False,
        "should_finalize_after_delivery": False,
    }


async def deliver_question(state: LiveInterviewState) -> dict[str, Any]:
    """Append the latest interviewer reply to messages (no interrupt side effects)."""
    reply = (state.get("latest_interviewer_reply") or "").strip()
    if not reply:
        if state.get("phase") == "closing":
            reply = _CLOSING_INVITE_DEFAULT
        elif state.get("phase") == "warmup":
            reply = _warmup_prompt(state.get("persona", "friendly_peer"), "this role")
        else:
            reply = current_question_text(state) or "Let's continue to the next question."

    action_type = state.get("latest_interviewer_action_type") or "question"
    messages = list(state.get("messages") or [])
    messages.append(
        {
            "role": "interviewer",
            "content": reply,
            "phase": state["phase"],
            "question_index": state["current_question_index"],
            "action_type": action_type,
            "timed_out": False,
            "audio_path": None,
            "duration_sec": None,
            "scratchpad_snapshot": None,
            "clarification_quality": None,
            "coach_feedback": None,
        }
    )

    return {
        "messages": messages,
        "latest_interviewer_reply": reply,
        "latest_interviewer_action_type": action_type,
    }


def route_after_delivery(state: LiveInterviewState) -> str:
    if state.get("should_finalize_after_delivery"):
        return "finalize_state"
    return "await_candidate_turn"


async def await_candidate_turn(state: LiveInterviewState) -> dict[str, Any]:
    """Isolated zero-side-effect interrupt node for candidate turn resumption."""
    payload = interrupt(
        {
            "phase": state["phase"],
            "question_index": state["current_question_index"],
        }
    )
    return {"pending_turn_input": payload}


async def _generate_hint(
    state: LiveInterviewState,
    question_text: str,
    scratchpad_snapshot: str | None,
) -> str:
    system_prompt = (
        "You are an interview coach giving a concise, helpful 1-2 sentence nudge without "
        "revealing the full answer.\n"
        "Address the candidate directly in second person ('you'/'your'). Start straight with "
        "the nudge—NEVER refer to 'the candidate' in third person and NEVER add meta commentary, "
        "status notes, or preambles (e.g., never say 'Candidate hasn't replied yet.').\n"
        f"Role: {state.get('target_role') or 'Candidate'} | Round: {state['round_type']} | "
        f"Phase: {state['phase']}\n"
        "If a <scratchpad> block is provided, review the candidate's code, SQL, "
        "or notes inside it when crafting your nudge.\n"
        f"{_TTS_HYGIENE_RULE}\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    user_content = f"Active prompt/question: {question_text}\n"
    if scratchpad_snapshot:
        user_content += (
            f"\nCandidate's shared scratchpad:\n"
            f"<scratchpad>\n{scratchpad_snapshot[:2000]}\n</scratchpad>\n"
        )
    recent = _format_recent_history(state.get("messages") or [], 4)
    user_content += f"\nRecent conversation:\n{recent}"

    resp = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="low",
    )
    return _sanitize_tts_text(_extract_response_text(resp)) or (
        "Think about the core trade-offs, concrete metrics, and edge cases involved."
    )


async def _generate_rephrase(state: LiveInterviewState, question_text: str) -> str:
    persona = state.get("persona", "friendly_peer")
    system_prompt = (
        "Rephrase the active interview question clearly in character without changing its core "
        "intent or giving away the answer.\n"
        f"Persona: {_persona_label(persona)} — {_PERSONA_INSTRUCTIONS.get(persona, '')}\n"
        f"{_TTS_HYGIENE_RULE}\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    user_content = f"Original prompt to rephrase:\n{question_text}"
    resp = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
        thinking_level="minimal",
    )
    return _sanitize_tts_text(_extract_response_text(resp)) or question_text


async def evaluate_turn_and_route(state: LiveInterviewState) -> dict[str, Any]:
    """Process candidate turn input, enforce caps/adaptive difficulty, and prepare next reply."""
    pending = state.get("pending_turn_input") or {}
    action_type = str(pending.get("action_type") or "answer")
    candidate_text = str(pending.get("text") or "").strip()
    audio_path = pending.get("audio_path")
    duration_sec = pending.get("duration_sec")
    scratchpad_snapshot = pending.get("scratchpad_snapshot")
    timed_out = bool(pending.get("timed_out", False))

    if action_type == "end_early":
        return {
            "pending_turn_input": None,
            "ended_early": True,
            "latest_coach_feedback": None,
        }

    active_question = current_question_text(state)

    if action_type == "hint":
        if state.get("eval_mode") != "coach":
            raise ValueError("Hints are only allowed in Coach Mode.")
        hint_reply = await _generate_hint(state, active_question, scratchpad_snapshot)
        return {
            "pending_turn_input": None,
            "hints_used_count": int(state.get("hints_used_count") or 0) + 1,
            "latest_interviewer_reply": hint_reply,
            "latest_interviewer_action_type": "hint",
            "latest_coach_feedback": None,
            "should_finalize_after_delivery": False,
        }

    if action_type == "rephrase":
        rephrased = await _generate_rephrase(state, active_question)
        return {
            "pending_turn_input": None,
            "latest_interviewer_reply": rephrased,
            "latest_interviewer_action_type": "rephrase",
            "latest_coach_feedback": None,
            "should_finalize_after_delivery": False,
        }

    messages = list(state.get("messages") or [])
    persona = state.get("persona", "friendly_peer")
    eval_mode = state.get("eval_mode", "exam")
    phase = state["phase"]

    # Closing phase uses dedicated ClosingTurnDecision schema (Implementation Decision #4)
    if phase == "closing":
        closing_count = int(state.get("closing_questions_count") or 0)
        is_final_closing = closing_count >= 1
        role_name = state.get("target_role") or "Role"
        system_prompt = (
            "You are wrapping up a live interview during the 'Questions for Us?' closing phase.\n"
            f"Persona: {_persona_label(persona)} — {_PERSONA_INSTRUCTIONS.get(persona, '')}\n"
            f"Role: {role_name} | Company Style: {state['company_style']}\n"
            f"{_coach_feedback_rule(eval_mode)}"
            f"Closing questions asked so far: {closing_count} (max 2).\n"
            "Classify the candidate's message as:\n"
            "- 'closing_done': candidate has no more questions / says thanks / wraps up. "
            "Write a brief, warm in-character goodbye in interviewer_reply.\n"
            "- 'closing_question': candidate asks a question about the role, team, or company. "
            + (
                "This is their 2nd and FINAL closing question: answer it thoughtfully in-character "
                "AND include a brief wrap-up and goodbye without inviting another question."
                if is_final_closing
                else "Answer thoughtfully in-character and invite at most one final question."
            )
            + (
                "If a <scratchpad> block is provided, consider its notes alongside "
                "the candidate's message.\n"
                f"{_TTS_HYGIENE_RULE}\n{UNTRUSTED_XML_BOUNDARY}"
            )
        )
        closing_body = candidate_text or (
            "[See shared scratchpad below]" if scratchpad_snapshot else ""
        )
        user_msg = f"<candidate_answer>\n{closing_body}\n</candidate_answer>"
        if scratchpad_snapshot:
            user_msg += (
                f"\n\nShared Scratchpad:\n"
                f"<scratchpad>\n{scratchpad_snapshot[:2000]}\n</scratchpad>"
            )

        closing_decision: ClosingTurnDecision = await ainvoke_with_retry(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_msg)],
            thinking_level="low",
            structured_schema=ClosingTurnDecision,
        )
        decision_dict = closing_decision.model_dump()
        decision_dict["interviewer_reply"] = (
            _sanitize_tts_text(decision_dict.get("interviewer_reply") or "")
            or "Thank you for your time today — best of luck with your next steps!"
        )
        coach_fb = (
            _sanitize_coach_feedback(decision_dict.get("coach_feedback"))
            if eval_mode == "coach"
            else None
        )

        messages.append(
            {
                "role": "candidate",
                "content": candidate_text,
                "phase": "closing",
                "question_index": -1,
                "action_type": "answer",
                "timed_out": timed_out,
                "audio_path": audio_path,
                "duration_sec": duration_sec,
                "scratchpad_snapshot": scratchpad_snapshot,
                "clarification_quality": None,
                "coach_feedback": coach_fb,
            }
        )

        if decision_dict["turn_classification"] == "closing_done":
            return {
                "pending_turn_input": None,
                "messages": messages,
                "latest_interviewer_reply": decision_dict["interviewer_reply"],
                "latest_coach_feedback": coach_fb,
                "latest_turn_classification": "closing_done",
                "latest_clarification_quality": "none",
                "latest_interviewer_action_type": "question",
                "should_finalize_after_delivery": True,
            }

        new_closing_count = closing_count + 1
        return {
            "pending_turn_input": None,
            "messages": messages,
            "closing_questions_count": new_closing_count,
            "latest_interviewer_reply": decision_dict["interviewer_reply"],
            "latest_coach_feedback": coach_fb,
            "latest_turn_classification": "closing_question",
            "latest_clarification_quality": "none",
            "latest_interviewer_action_type": "question",
            "should_finalize_after_delivery": new_closing_count >= 2,
        }

    # Warmup or Core phase -> TurnDecision
    plan = [dict(item) for item in (state.get("question_plan") or [])]
    q_idx = int(state.get("current_question_index") or 0)
    probe_count = int(state.get("current_probe_count") or 0)
    clarify_count = int(state.get("current_clarify_count") or 0)
    adaptive = bool(state.get("adaptive_difficulty", True))
    diff_level = int(state.get("current_difficulty_level") or 3)

    upcoming_item: dict | None = None
    if phase == "warmup" and plan:
        upcoming_item = plan[0]
    elif phase == "core" and (q_idx + 1) < len(plan):
        upcoming_item = plan[q_idx + 1]

    probing_closed = probe_count >= 2 or phase == "warmup"
    clarify_closed = clarify_count >= 2

    upcoming_prompt_note = (
        f"Upcoming core question (index {upcoming_item['index']}, competency="
        f"'{upcoming_item['competency']}', target_depth={upcoming_item['target_depth']}): "
        f"{upcoming_item['question']}"
        if upcoming_item is not None
        else "No remaining core questions; advancing past the current question enters the "
        "'Questions for Us?' closing phase."
    )

    probe_rule = (
        "PROBING IS CLOSED — you MUST set should_probe=false and advance."
        if probing_closed
        else "may probe if answer is vague/shallow."
    )
    clarify_rule = (
        "CLARIFYING IS CLOSED — politely decline further clarifications and invite an answer."
        if clarify_closed
        else "answer clarifying_question in character."
    )

    system_prompt = (
        "You are conducting a live structured interview.\n"
        f"Persona: {_persona_label(persona)} — {_PERSONA_INSTRUCTIONS.get(persona, '')}\n"
        f"Round: {state['round_type']} | Company Style: {state['company_style']} | "
        f"Target Level: {state['target_level']} | Stretch Role Coaching: "
        f"{state['stretch_role_coaching']}\n"
        f"{_coach_feedback_rule(eval_mode)}"
        f"Current Phase: {phase} | Current Question Index: {q_idx} | "
        f"Current Difficulty Level: {diff_level}/5 | Adaptive Difficulty: {adaptive}\n"
        f"Active Question/Probe: {active_question}\n"
        f"{upcoming_prompt_note}\n"
        f"Probe count on current question: {probe_count}/2 ({probe_rule})\n"
        f"Clarifications used on current question: {clarify_count}/2 ({clarify_rule})\n"
        f"Candidate Timed Out: {timed_out}\n"
        "Turn classification rules "
        "(during warmup/core only use 'answer' or 'clarifying_question'):\n"
        "- 'clarifying_question': candidate asks a question to clarify constraints, "
        "scope, or requirements.\n"
        "  Set clarification_quality='smart' if insightful "
        "(edge cases, scale, trade-offs, ambiguity), 'neutral' otherwise.\n"
        "- 'answer': candidate provides an answer (even partial/brief). "
        "Set clarification_quality='none'.\n"
        "  If timed_out is True, set should_probe=false and transition smoothly to the "
        "upcoming question (or closing).\n"
        "  If adaptive_difficulty is True and either difficulty_delta != 0 OR the upcoming "
        "question's target_depth differs from current_difficulty_level, adapt the upcoming "
        "question around its SAME competency in adapted_next_question and ask it in "
        "interviewer_reply (unless probing).\n"
        "  When phase == 'warmup' and turn_classification == 'answer', acknowledge their "
        "intro and ask the upcoming core question (index 0) verbatim.\n"
        "  When advancing to the upcoming core question (should_probe=false), weave a "
        "brief natural transition into that exact upcoming question (or closing invitation "
        "if none remain).\n"
        "  When a <scratchpad> block is present, inspect and evaluate its code, SQL, diagrams, "
        "or outline directly alongside <candidate_answer> as part of the response.\n"
        f"{_TTS_HYGIENE_RULE}\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )

    cand_body = candidate_text or (
        "[Timed out]"
        if timed_out
        else ("[See shared scratchpad below]" if scratchpad_snapshot else "")
    )
    user_parts = [
        f"Recent conversation:\n{_format_recent_history(messages, 6)}",
        f"<candidate_answer>\n{cand_body}\n</candidate_answer>",
    ]
    if state.get("retake_type") == "micro_drill" and phase == "core":
        notes = state.get("micro_drill_notes") or []
        matching_note = notes[q_idx] if 0 <= q_idx < len(notes) else None
        if matching_note:
            user_parts.append(
                "Prior Micro-Drill Gap Notes (probe whether the candidate closed these gaps):\n"
                f"- What was missing: {matching_note.get('whats_missing') or 'N/A'}\n"
                f"- How to improve: {matching_note.get('how_to_improve') or 'N/A'}"
            )
    if scratchpad_snapshot:
        user_parts.append(
            f"Candidate shared scratchpad:\n"
            f"<scratchpad>\n{scratchpad_snapshot[:3000]}\n</scratchpad>"
        )

    turn_thinking_level: FlashLiteThinkingLevel = (
        "low" if (phase == "warmup" or timed_out) else "medium"
    )
    decision: TurnDecision = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), HumanMessage(content="\n\n".join(user_parts))],
        thinking_level=turn_thinking_level,
        structured_schema=TurnDecision,
    )
    decision_dict = decision.model_dump()
    if timed_out:
        decision_dict["should_probe"] = False
        decision_dict["difficulty_delta"] = 0
    decision_dict["interviewer_reply"] = _sanitize_tts_text(
        decision_dict.get("interviewer_reply") or ""
    )
    if decision_dict.get("adapted_next_question"):
        decision_dict["adapted_next_question"] = _sanitize_tts_text(
            str(decision_dict["adapted_next_question"])
        )

    turn_class = decision_dict["turn_classification"]
    if turn_class in ("closing_question", "closing_done"):
        turn_class = "answer"

    coach_fb = (
        _sanitize_coach_feedback(decision_dict.get("coach_feedback"))
        if eval_mode == "coach"
        else None
    )

    if turn_class == "clarifying_question":
        if clarify_count < 2:
            clar_q = decision_dict["clarification_quality"]
            if clar_q == "none":
                clar_q = "neutral"
            messages.append(
                {
                    "role": "candidate",
                    "content": candidate_text,
                    "phase": phase,
                    "question_index": q_idx,
                    "action_type": "clarify",
                    "timed_out": timed_out,
                    "audio_path": audio_path,
                    "duration_sec": duration_sec,
                    "scratchpad_snapshot": scratchpad_snapshot,
                    "clarification_quality": clar_q,
                    "coach_feedback": coach_fb,
                }
            )
            return {
                "pending_turn_input": None,
                "messages": messages,
                "current_clarify_count": clarify_count + 1,
                "latest_interviewer_reply": decision_dict["interviewer_reply"],
                "latest_coach_feedback": coach_fb,
                "latest_turn_classification": "clarifying_question",
                "latest_clarification_quality": clar_q,
                "latest_interviewer_action_type": "clarify",
                "should_finalize_after_delivery": False,
            }

        # Deterministic cap at 2 clarifying questions: politely decline without advancing
        decline_reply = _CLARIFY_LIMIT_REPLIES.get(
            persona, _CLARIFY_LIMIT_REPLIES["friendly_peer"]
        )
        messages.append(
            {
                "role": "candidate",
                "content": candidate_text,
                "phase": phase,
                "question_index": q_idx,
                "action_type": "clarify",
                "timed_out": timed_out,
                "audio_path": audio_path,
                "duration_sec": duration_sec,
                "scratchpad_snapshot": scratchpad_snapshot,
                "clarification_quality": "neutral",
                "coach_feedback": coach_fb,
            }
        )
        return {
            "pending_turn_input": None,
            "messages": messages,
            "latest_interviewer_reply": decline_reply,
            "latest_coach_feedback": coach_fb,
            "latest_turn_classification": "clarifying_question",
            "latest_clarification_quality": "neutral",
            "latest_interviewer_action_type": "clarify",
            "should_finalize_after_delivery": False,
        }

    # Candidate answer branch
    messages.append(
        {
            "role": "candidate",
            "content": candidate_text,
            "phase": phase,
            "question_index": q_idx,
            "action_type": "answer",
            "timed_out": timed_out,
            "audio_path": audio_path,
            "duration_sec": duration_sec,
            "scratchpad_snapshot": scratchpad_snapshot,
            "clarification_quality": None,
            "coach_feedback": coach_fb,
        }
    )

    if phase == "warmup":
        first_q = plan[0]["question"] if plan else "Tell me about a project you are proud of."
        if timed_out:
            prefix = _TIMEOUT_TRANSITIONS.get(persona, _TIMEOUT_TRANSITIONS["friendly_peer"])
            reply = f"{prefix} Let's move to our first core question: {first_q}"
            action_out = "timeout_transition"
        else:
            reply = decision_dict["interviewer_reply"]
            action_out = "question"

        return {
            "pending_turn_input": None,
            "messages": messages,
            "phase": "core",
            "current_question_index": 0,
            "current_probe_count": 0,
            "current_clarify_count": 0,
            "current_core_question_attempted": False,
            "latest_interviewer_reply": reply,
            "latest_coach_feedback": coach_fb,
            "latest_turn_classification": "answer",
            "latest_clarification_quality": "none",
            "latest_interviewer_action_type": action_out,
            "should_finalize_after_delivery": False,
        }

    # Core phase answer
    attempted_core = int(state.get("attempted_core_questions") or 0)
    if not state.get("current_core_question_attempted", False):
        attempted_core += 1

    # Probing branch (only when not timed_out and probe_count < 2)
    if not timed_out and decision_dict["should_probe"] and probe_count < 2:
        return {
            "pending_turn_input": None,
            "messages": messages,
            "attempted_core_questions": attempted_core,
            "current_core_question_attempted": True,
            "current_probe_count": probe_count + 1,
            "latest_interviewer_reply": decision_dict["interviewer_reply"],
            "latest_coach_feedback": coach_fb,
            "latest_turn_classification": "answer",
            "latest_clarification_quality": "none",
            "latest_interviewer_action_type": "probe",
            "should_finalize_after_delivery": False,
        }

    # Advancing past current core question (normal, timed_out, or deterministic probe cap)
    next_idx = q_idx + 1
    new_diff = diff_level
    diff_delta = int(decision_dict["difficulty_delta"])
    if adaptive and diff_delta != 0:
        new_diff = max(1, min(5, diff_level + diff_delta))
    if adaptive and next_idx < len(plan) and (
        diff_delta != 0 or new_diff != int(plan[next_idx].get("target_depth") or new_diff)
    ):
        plan[next_idx]["target_depth"] = new_diff
        adapted_q = (decision_dict.get("adapted_next_question") or "").strip()
        if adapted_q:
            plan[next_idx]["question"] = adapted_q

    override_probe_cap = bool(not timed_out and decision_dict["should_probe"] and probe_count >= 2)

    if next_idx < len(plan):
        next_phase = "core"
        next_q_idx = next_idx
        next_question_str = plan[next_idx]["question"]
        if timed_out:
            prefix = _TIMEOUT_TRANSITIONS.get(persona, _TIMEOUT_TRANSITIONS["friendly_peer"])
            reply = f"{prefix} Let's move to the next question: {next_question_str}"
            action_out = "timeout_transition"
        elif override_probe_cap:
            reply = (
                "Thank you for that detail. Let's move to the next question: "
                f"{next_question_str}"
            )
            action_out = "question"
        else:
            reply = decision_dict["interviewer_reply"] or next_question_str
            action_out = "question"
    else:
        next_phase = "closing"
        next_q_idx = -1
        if timed_out:
            prefix = _TIMEOUT_TRANSITIONS.get(persona, _TIMEOUT_TRANSITIONS["friendly_peer"])
            reply = f"{prefix} {_CLOSING_INVITE_DEFAULT}"
            action_out = "timeout_transition"
        elif override_probe_cap:
            reply = _CLOSING_INVITE_DEFAULT
            action_out = "question"
        else:
            reply = decision_dict["interviewer_reply"] or _CLOSING_INVITE_DEFAULT
            action_out = "question"

    return {
        "pending_turn_input": None,
        "messages": messages,
        "question_plan": plan,
        "current_difficulty_level": new_diff,
        "phase": next_phase,
        "current_question_index": next_q_idx,
        "current_probe_count": 0,
        "current_clarify_count": 0,
        "attempted_core_questions": attempted_core,
        "current_core_question_attempted": False,
        "latest_interviewer_reply": reply,
        "latest_coach_feedback": coach_fb,
        "latest_turn_classification": "answer",
        "latest_clarification_quality": "none",
        "latest_interviewer_action_type": action_out,
        "should_finalize_after_delivery": False,
    }


def route_after_evaluation(state: LiveInterviewState) -> str:
    if state.get("ended_early"):
        return "finalize_state"
    return "deliver_question"


async def finalize_state(state: LiveInterviewState) -> dict[str, Any]:
    """Mark graph phase='finished' (DB sync/status owned atomically by /turn)."""
    return {
        "phase": "finished",
        "pending_turn_input": None,
    }

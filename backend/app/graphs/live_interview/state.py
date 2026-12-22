from typing import Literal, NotRequired, TypedDict

from pydantic import BaseModel, Field

_COACH_FEEDBACK_DESC = (
    "In coach mode, concise 1-2 sentence feedback addressed directly TO the candidate "
    "in second person ('you'/'your') on how to improve their response. Never refer to "
    "'the candidate' in third person or give instructions to the interviewer. In exam mode, null."
)


class TurnDecision(BaseModel):
    """Structured output returned by evaluate_turn_and_route during warmup/core."""

    turn_classification: Literal[
        "answer", "clarifying_question", "closing_question", "closing_done"
    ]
    clarification_quality: Literal["smart", "neutral", "none"] = "none"
    should_probe: bool
    difficulty_delta: Literal[-1, 0, 1]
    interviewer_reply: str
    adapted_next_question: str | None = None
    coach_feedback: str | None = Field(default=None, description=_COACH_FEEDBACK_DESC)


class ClosingTurnDecision(BaseModel):
    """Dedicated closing-phase structured output (Implementation Decision #4)."""

    turn_classification: Literal["closing_question", "closing_done"]
    interviewer_reply: str
    coach_feedback: str | None = Field(default=None, description=_COACH_FEEDBACK_DESC)


class PlannedQuestion(BaseModel):
    """Single planned core interview question produced by plan_session."""

    question: str
    competency: str
    target_depth: int = Field(ge=1, le=5)


class SessionPlanOutput(BaseModel):
    """Structured plan returned by plan_session."""

    questions: list[PlannedQuestion]


class LiveInterviewState(TypedDict):
    """Plain JSON-serializable state for live_interview_graph (LANGGRAPH_STRICT_MSGPACK=true)."""

    session_id: str
    modality: Literal["voice", "text"]
    eval_mode: Literal["exam", "coach"]
    round_type: str
    persona: str
    company_style: str
    candidate_level: str
    target_level: str
    stretch_role_coaching: bool
    adaptive_difficulty: bool
    current_difficulty_level: int
    phase: Literal["warmup", "core", "closing", "finished"]
    question_plan: list[dict]
    current_question_index: int
    current_probe_count: int
    current_clarify_count: int
    closing_questions_count: int
    attempted_core_questions: int
    current_core_question_attempted: bool
    hints_used_count: int
    context_brief: dict
    messages: list[dict]
    latest_interviewer_reply: str
    latest_coach_feedback: str | None
    latest_turn_classification: (
        Literal["answer", "clarifying_question", "closing_question", "closing_done"] | None
    )
    latest_clarification_quality: Literal["smart", "neutral", "none"] | None
    latest_interviewer_action_type: (
        Literal["question", "probe", "clarify", "hint", "rephrase", "timeout_transition"] | None
    )
    pending_turn_input: dict | None
    ended_early: bool
    should_finalize_after_delivery: bool

    # Optional setup fields passed at /start for plan_session
    target_role: NotRequired[str]
    length_preset: NotRequired[str | None]
    warmup_enabled: NotRequired[bool]
    topic: NotRequired[str | None]
    jd_text: NotRequired[str | None]
    custom_description: NotRequired[str | None]
    retake_type: NotRequired[str | None]
    parent_question_plan: NotRequired[list[dict] | None]
    parent_attempted_core_questions: NotRequired[int | None]
    micro_drill_notes: NotRequired[list[dict] | None]

from typing import Literal, NotRequired, TypedDict


class PostInterviewState(TypedDict):
    """State for post_interview_graph (parallel specialist fan-out -> sequential synthesis)."""

    session_id: str
    user_id: str
    ended_early: bool
    modality: Literal["voice", "text"]
    eval_mode: Literal["exam", "coach"]
    round_type: str
    persona: str
    company_style: str
    candidate_level: str
    target_level: str
    stretch_role_coaching: bool
    target_role: str
    parent_session_id: str | None
    retake_type: str | None
    context_brief: dict
    question_plan: list[dict]
    attempted_core_questions: int
    turns: list[dict]

    # Sequential audio_delivery_analysis output
    voice_delivery_metrics: NotRequired[dict | None]

    # Disjoint parallel specialist outputs
    rubric_scores: NotRequired[list[dict]]
    question_grades: NotRequired[list[dict]]
    closing_questions_grade: NotRequired[dict | None]
    own_voice_rewrites: NotRequired[dict[str, str]]
    annotated_segments: NotRequired[list[dict]]
    red_flags: NotRequired[list[dict]]

    # Sequential retake_diff_and_synthesize outputs
    overall_score: NotRequired[int]
    letter_grade: NotRequired[str]
    question_evaluations: NotRequired[list[dict]]
    areas_of_improvement: NotRequired[list[dict]]
    retake_comparison: NotRequired[dict | None]

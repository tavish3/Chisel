from typing import Any, Literal

from pydantic import BaseModel, Field


class PillarScore(BaseModel):
    pillar: str
    score: float = Field(ge=0.0, le=10.0)
    rationale: str


class QuestionGradeOutput(BaseModel):
    """Structured output returned by rubric_evidence_grader (before merging own_voice_rewrite)."""

    question_index: int
    question_text: str
    score: float = Field(ge=0.0, le=10.0)
    evidence_quote: str
    whats_good: str
    whats_missing: str
    how_to_improve: str
    confidence: Literal["high", "medium", "low"]
    confidence_reason: str
    timed_out: bool = False
    timeout_diagnosis: str | None = None


class QuestionEvaluation(QuestionGradeOutput):
    """Final persisted evaluation item after merging own_voice_rewriter output."""

    own_voice_rewrite: str


class AreaOfImprovement(BaseModel):
    area: str
    priority: Literal["high", "medium", "low"]
    actionable_tip: str


class AnnotatedSegment(BaseModel):
    turn_index: int
    text: str
    start_ms: int | None = None
    end_ms: int | None = None
    label: Literal["strong", "vague", "missed", "neutral"]
    tooltip_note: str | None = None


class RedFlagItem(BaseModel):
    category: Literal[
        "badmouthing_employer",
        "no_ownership",
        "dodged_question",
        "missing_metrics",
        "overclaiming",
    ]
    severity: Literal["warning", "critical"]
    evidence_quote: str
    explanation: str


class VoiceDeliveryMetrics(BaseModel):
    average_wpm: int
    pace_assessment: Literal["dragging", "optimal", "rushing"]
    total_filler_count: int
    fillers_per_minute: float
    filler_breakdown: dict[str, int]
    long_silences: list[dict[str, Any]]
    rambling_turn_indices: list[int]
    summary: str


class RetakeComparison(BaseModel):
    parent_session_id: str
    retake_type: Literal["polish", "transfer", "micro_drill"]
    score_delta: int
    pillar_deltas: dict[str, float]
    improvements_verified: list[str]
    remaining_gaps: list[str]
    verdict: str


class RetakeComparisonLLMOutput(BaseModel):
    """Flat structured output for comparative retake judging."""

    improvements_verified: list[str]
    remaining_gaps: list[str]
    verdict: str


class ClosingQuestionsGrade(BaseModel):
    score: float = Field(ge=0.0, le=10.0)
    feedback: str


class RubricGradingResult(BaseModel):
    """Flat structured output for rubric_evidence_grader."""

    rubric_scores: list[PillarScore]
    question_grades: list[QuestionGradeOutput]
    closing_questions_grade: ClosingQuestionsGrade | None = None


class OwnVoiceRewriteItem(BaseModel):
    question_index: int
    own_voice_rewrite: str


class OwnVoiceRewritesResult(BaseModel):
    """Flat structured output for own_voice_rewriter."""

    rewrites: list[OwnVoiceRewriteItem]


class TranscriptAnnotationItem(BaseModel):
    turn_index: int
    text: str
    label: Literal["strong", "vague", "missed", "neutral"]
    tooltip_note: str | None = None


class TranscriptAnnotationsResult(BaseModel):
    """Flat structured output for transcript_annotator (no timestamps; aligned in Python)."""

    segments: list[TranscriptAnnotationItem]


class RedFlagsResult(BaseModel):
    """Flat structured output for red_flag_detector."""

    red_flags: list[RedFlagItem]


class ChecklistSuggestion(BaseModel):
    topic: str
    action_item: str


class SynthesisResult(BaseModel):
    """Flat structured output for areas_of_improvement + deduplicated study checklist."""

    areas_of_improvement: list[AreaOfImprovement]
    new_checklist_items: list[ChecklistSuggestion]


class RetryEvaluationResponse(BaseModel):
    status: str

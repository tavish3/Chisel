import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.services.presets import PRESET_BY_ID, default_warmup_for_length


class PresetItemSchema(BaseModel):
    id: str
    name: str
    description: str
    round_type: str
    target_level: str
    persona: str
    company_style: str
    default_role: str
    topic: str


class PersonaOptionSchema(BaseModel):
    id: str
    label: str
    description: str
    voice_name: str
    style: str


class CompanyStyleOptionSchema(BaseModel):
    id: str
    label: str
    description: str


class RoundConfigSchema(BaseModel):
    id: str
    label: str
    conciseness_window_sec: int
    rubric_pillars: list[str]


class LengthPresetSchema(BaseModel):
    id: str
    label: str
    question_count: int
    default_warmup: bool


class PresetsResponse(BaseModel):
    presets: list[PresetItemSchema]
    personas: list[PersonaOptionSchema]
    company_styles: list[CompanyStyleOptionSchema]
    round_types: list[RoundConfigSchema]
    length_presets: list[LengthPresetSchema]
    candidate_levels: list[str]
    target_levels: list[str]


class ResumeResponse(BaseModel):
    id: uuid.UUID
    filename: str
    detected_level: str
    parsed_json: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}


class SessionCreateRequest(BaseModel):
    modality: Literal["voice", "text"]
    eval_mode: Literal["exam", "coach"]
    round_type: Literal["behavioral", "technical", "case_study", "hr_culture"]
    persona: Literal[
        "friendly_peer",
        "skeptical_hiring_manager",
        "startup_founder",
        "bar_raiser",
    ]
    company_style: Literal[
        "none",
        "faang_lp",
        "scrappy_startup",
        "consulting_case",
        "enterprise",
    ] = "none"
    candidate_level: Literal[
        "fresher",
        "junior",
        "mid",
        "senior",
        "lead",
        "career_switcher",
    ]
    target_level: Literal["intern", "junior", "mid", "senior", "lead"]
    adaptive_difficulty: bool = True
    length_preset: Literal["sprint_10m", "standard_30m", "full_45m"] = "standard_30m"
    time_limit_sec: Literal[60, 90, 120, 180] | None = None
    think_time_sec: int = Field(default=6, ge=5, le=10)
    warmup_enabled: bool | None = None

    preset_id: str | None = None
    topic: str | None = None
    jd_text: str | None = None
    custom_description: str | None = None
    resume_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def validate_setup(self) -> "SessionCreateRequest":
        self.preset_id = (
            self.preset_id.strip() if self.preset_id and self.preset_id.strip() else None
        )
        self.topic = self.topic.strip() if self.topic and self.topic.strip() else None
        self.jd_text = self.jd_text.strip() if self.jd_text and self.jd_text.strip() else None
        self.custom_description = (
            self.custom_description.strip()
            if self.custom_description and self.custom_description.strip()
            else None
        )

        if not any(
            [
                self.preset_id,
                self.topic,
                self.jd_text,
                self.custom_description,
                self.resume_id,
            ]
        ):
            raise ValueError(
                "Provide at least one context input: preset_id, topic, jd_text, "
                "custom_description, or resume_id."
            )

        if self.preset_id is not None and self.preset_id not in PRESET_BY_ID:
            raise ValueError(f"Unknown preset_id: {self.preset_id}")

        if self.modality == "text" and self.time_limit_sec is not None:
            raise ValueError("time_limit_sec must be null when modality is 'text'.")

        if self.warmup_enabled is None:
            self.warmup_enabled = default_warmup_for_length(self.length_preset)

        return self


class SessionCreatedResponse(BaseModel):
    session_id: uuid.UUID
    title: str
    target_role: str
    status: str


class RetakeCreateRequest(BaseModel):
    retake_type: Literal["polish", "transfer", "micro_drill"]
    question_indices: list[int] | None = None


class SessionSummaryResponse(BaseModel):
    id: uuid.UUID
    parent_session_id: uuid.UUID | None = None
    retake_type: str | None = None
    preset_id: str | None = None
    target_role: str
    title: str
    status: str
    modality: str
    eval_mode: str
    round_type: str
    persona: str
    company_style: str
    candidate_level: str
    target_level: str
    length_preset: str | None = None
    attempted_core_questions: int
    overall_score: int | None = None
    letter_grade: str | None = None
    created_at: datetime
    completed_at: datetime | None = None

    model_config = {"from_attributes": True}


class SessionListResponse(BaseModel):
    items: list[SessionSummaryResponse]
    total: int


class SessionTurnResponse(BaseModel):
    id: uuid.UUID
    turn_index: int
    phase: str
    question_index: int
    speaker: str
    action_type: str
    transcript: str
    word_timestamps: list[dict[str, Any]] | None = None
    audio_path: str | None = None
    duration_sec: float | None = None
    scratchpad_snapshot: str | None = None
    timed_out: bool
    clarification_quality: str | None = None
    coach_feedback: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class SessionDetailResponse(BaseModel):
    id: uuid.UUID
    parent_session_id: uuid.UUID | None = None
    retake_type: str | None = None
    preset_id: str | None = None
    target_role: str
    title: str
    status: str
    modality: str
    eval_mode: str
    round_type: str
    persona: str
    company_style: str
    candidate_level: str
    target_level: str
    stretch_role_coaching: bool
    adaptive_difficulty: bool
    current_difficulty_level: int
    current_phase: str
    current_question_index: int
    length_preset: str | None = None
    time_limit_sec: int | None = None
    think_time_sec: int
    warmup_enabled: bool
    topic: str | None = None
    jd_text: str | None = None
    custom_description: str | None = None
    resume_id: uuid.UUID | None = None
    context_brief: dict[str, Any] | None = None
    question_plan: list[dict[str, Any]] | None = None
    attempted_core_questions: int
    hints_used_count: int
    overall_score: int | None = None
    letter_grade: str | None = None
    created_at: datetime
    evaluating_started_at: datetime | None = None
    completed_at: datetime | None = None
    turns: list[SessionTurnResponse]
    report: dict[str, Any] | None = None


class PauseResponse(BaseModel):
    status: str


class LastInterviewerTurn(BaseModel):
    turn_index: int
    phase: str
    question_index: int
    action_type: str
    transcript: str


class ResumeSessionResponse(BaseModel):
    status: str
    last_interviewer_turn: LastInterviewerTurn | None = None

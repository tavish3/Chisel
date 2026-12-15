from typing import Literal

from pydantic import BaseModel

TurnActionType = Literal["answer", "hint", "rephrase", "end_early"]


class TurnResumePayload(BaseModel):
    """Payload passed via LangGraph Command(resume=...) into await_candidate_turn."""

    text: str
    action_type: TurnActionType
    audio_path: str | None = None
    duration_sec: float | None = None
    scratchpad_snapshot: str | None = None
    timed_out: bool = False

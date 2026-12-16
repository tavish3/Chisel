import uuid
from datetime import datetime

from pydantic import BaseModel, Field, model_validator


def _clean_tags(raw_tags: list[str] | None) -> list[str]:
    if not raw_tags:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        t = tag.strip()
        if not t:
            continue
        key = t.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(t[:48])
    return cleaned


class AutoStarStoryOutput(BaseModel):
    """Structured output returned by gemini-3.5-flash-lite for auto-STAR extraction."""

    title: str
    situation: str
    task: str
    action: str
    result: str
    tags: list[str]


class StoryCreateRequest(BaseModel):
    source_turn_id: uuid.UUID | None = None
    title: str | None = None
    situation: str | None = None
    task: str | None = None
    action: str | None = None
    result: str | None = None
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_create(self) -> "StoryCreateRequest":
        self.title = self.title.strip() if self.title and self.title.strip() else None
        self.situation = (
            self.situation.strip() if self.situation and self.situation.strip() else None
        )
        self.task = self.task.strip() if self.task and self.task.strip() else None
        self.action = self.action.strip() if self.action and self.action.strip() else None
        self.result = self.result.strip() if self.result and self.result.strip() else None
        self.tags = _clean_tags(self.tags)

        if self.source_turn_id is None:
            missing = [
                field_name
                for field_name, val in (
                    ("title", self.title),
                    ("situation", self.situation),
                    ("task", self.task),
                    ("action", self.action),
                    ("result", self.result),
                )
                if not val
            ]
            if missing:
                raise ValueError(
                    "Provide either source_turn_id or full STAR fields "
                    f"(missing: {', '.join(missing)})."
                )
        return self


class StoryUpdateRequest(BaseModel):
    title: str | None = None
    situation: str | None = None
    task: str | None = None
    action: str | None = None
    result: str | None = None
    tags: list[str] | None = None

    @model_validator(mode="after")
    def validate_update(self) -> "StoryUpdateRequest":
        for field_name in ("title", "situation", "task", "action", "result"):
            val = getattr(self, field_name)
            if val is not None:
                cleaned = val.strip()
                if not cleaned:
                    raise ValueError(f"{field_name} cannot be empty.")
                setattr(self, field_name, cleaned)
        if self.tags is not None:
            self.tags = _clean_tags(self.tags)
        return self


class StoryResponse(BaseModel):
    id: uuid.UUID
    source_turn_id: uuid.UUID | None = None
    title: str
    situation: str
    task: str
    action: str
    result: str
    tags: list[str]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

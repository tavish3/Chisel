from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.security import get_current_user
from app.db.models import User
from app.schemas.session import (
    CompanyStyleOptionSchema,
    LengthPresetSchema,
    PersonaOptionSchema,
    PresetItemSchema,
    PresetsResponse,
    RoundConfigSchema,
)
from app.services.presets import (
    CANDIDATE_LEVELS,
    COMPANY_STYLE_OPTIONS,
    CURATED_PRESETS,
    LENGTH_PRESETS,
    PERSONA_OPTIONS,
    ROUND_CONFIGS,
    TARGET_LEVELS,
)

router = APIRouter(prefix="/presets", tags=["presets"])


@router.get("", response_model=PresetsResponse)
async def list_presets(
    _current_user: Annotated[User, Depends(get_current_user)],
) -> PresetsResponse:
    return PresetsResponse(
        presets=[PresetItemSchema(**asdict(p)) for p in CURATED_PRESETS],
        personas=[PersonaOptionSchema(**asdict(p)) for p in PERSONA_OPTIONS],
        company_styles=[CompanyStyleOptionSchema(**asdict(c)) for c in COMPANY_STYLE_OPTIONS],
        round_types=[
            RoundConfigSchema(
                id=r.id,
                label=r.label,
                conciseness_window_sec=r.conciseness_window_sec,
                rubric_pillars=list(r.rubric_pillars),
            )
            for r in ROUND_CONFIGS.values()
        ],
        length_presets=[LengthPresetSchema(**asdict(lp)) for lp in LENGTH_PRESETS.values()],
        candidate_levels=list(CANDIDATE_LEVELS),
        target_levels=list(TARGET_LEVELS),
    )

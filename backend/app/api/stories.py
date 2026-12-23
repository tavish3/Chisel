import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.db.models import InterviewSession, SessionTurn, StoryBankEntry, User
from app.db.session import get_db
from app.schemas.story_bank import (
    AutoStarStoryOutput,
    StoryCreateRequest,
    StoryResponse,
    StoryUpdateRequest,
    _clean_tags,
)
from app.services.gemini_client import (
    UNTRUSTED_XML_BOUNDARY,
    ainvoke_with_retry,
    format_gemini_error_message,
    is_rate_limit_error,
    strip_prompt_xml_tags,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stories", tags=["stories"])


def _question_context_for_turn(session: InterviewSession, turn: SessionTurn) -> str:
    if turn.phase == "core" and session.question_plan:
        for item in session.question_plan:
            if isinstance(item, dict) and int(item.get("index", -1)) == turn.question_index:
                return str(item.get("question") or "")
    return session.topic or session.target_role


@router.get("", response_model=list[StoryResponse])
async def list_stories(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    tag: str | None = None,
) -> list[StoryBankEntry]:
    stmt = select(StoryBankEntry).where(StoryBankEntry.user_id == current_user.id)
    if tag and tag.strip():
        tag_lower = tag.strip().lower()
        stmt = stmt.where(
            text(
                "EXISTS (SELECT 1 FROM unnest(story_bank_entries.tags) AS t "
                "WHERE lower(t) = :tag_lower)"
            ).bindparams(tag_lower=tag_lower)
        )
    stmt = stmt.order_by(StoryBankEntry.updated_at.desc(), StoryBankEntry.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


@router.post("", response_model=StoryResponse, status_code=status.HTTP_201_CREATED)
async def create_story(
    payload: StoryCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StoryBankEntry:
    if payload.source_turn_id is None:
        entry = StoryBankEntry(
            user_id=current_user.id,
            source_turn_id=None,
            title=payload.title or "",
            situation=payload.situation or "",
            task=payload.task or "",
            action=payload.action or "",
            result=payload.result or "",
            tags=payload.tags,
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)
        return entry

    row = (
        await db.execute(
            select(SessionTurn, InterviewSession)
            .join(InterviewSession, SessionTurn.session_id == InterviewSession.id)
            .where(
                SessionTurn.id == payload.source_turn_id,
                InterviewSession.user_id == current_user.id,
            )
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source turn not found",
        )

    turn, session = row
    existing_story = (
        await db.execute(
            select(StoryBankEntry).where(
                StoryBankEntry.user_id == current_user.id,
                StoryBankEntry.source_turn_id == payload.source_turn_id,
            )
        )
    ).scalar_one_or_none()
    if existing_story is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This turn is already saved in your Story Bank.",
        )

    if turn.speaker != "candidate":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only candidate responses can be saved to the Story Bank.",
        )

    transcript = (turn.transcript or "").strip()
    scratchpad = (turn.scratchpad_snapshot or "").strip()
    if not transcript and not scratchpad:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Source turn has no response content to extract.",
        )

    question_prompt = _question_context_for_turn(session, turn)
    system_prompt = (
        "You structure an interview response into a concise, reusable STAR story.\n"
        "Rules:\n"
        "1. Use ONLY facts, technologies, projects, and metrics stated by the candidate—"
        "never invent fake numbers or outcomes.\n"
        "2. Populate title (short memorable slug/title), situation, task, action, and result.\n"
        "3. In tags, return 3-6 lowercase hyphenated tags covering BOTH behavioral themes "
        "(e.g. ownership, conflict, leadership, ambiguity, failure, scalability) AND question "
        "archetypes this story answers (e.g. tell-me-about-a-time, cross-team-conflict, "
        "system-tradeoff, tight-deadline).\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )
    user_content = (
        f"Target Role: {session.target_role} | Round Type: {session.round_type}\n"
        f"Prompt / Question: {question_prompt}\n"
        f"Candidate Response:\n<candidate_answer>\n{transcript}\n</candidate_answer>"
    )
    if scratchpad:
        user_content += f"\n\nShared Scratchpad:\n<scratchpad>\n{scratchpad[:2000]}\n</scratchpad>"

    try:
        auto_star: AutoStarStoryOutput = await ainvoke_with_retry(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
            thinking_level="low",
            structured_schema=AutoStarStoryOutput,
        )
    except Exception as exc:
        if is_rate_limit_error(exc):
            logger.warning(
                "Story extraction hit transient Gemini error for turn %s: %s",
                turn.id,
                exc,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=format_gemini_error_message(exc, "extracting this story"),
            ) from exc
        logger.exception("Story extraction failed for turn %s", turn.id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not extract a STAR story right now. Please try again.",
        ) from exc

    merged_tags = payload.tags if payload.tags else _clean_tags(
        [t.lower() for t in auto_star.tags]
    )
    entry = StoryBankEntry(
        user_id=current_user.id,
        source_turn_id=turn.id,
        title=(
            strip_prompt_xml_tags(payload.title or auto_star.title)
            or f"{session.target_role} Story"
        ),
        situation=strip_prompt_xml_tags(payload.situation or auto_star.situation) or transcript,
        task=strip_prompt_xml_tags(payload.task or auto_star.task) or question_prompt,
        action=strip_prompt_xml_tags(payload.action or auto_star.action) or transcript,
        result=(
            strip_prompt_xml_tags(payload.result or auto_star.result)
            or "Outcome captured in interview."
        ),
        tags=merged_tags,
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return entry


@router.patch("/{story_id}", response_model=StoryResponse)
async def update_story(
    story_id: uuid.UUID,
    payload: StoryUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StoryBankEntry:
    entry = (
        await db.execute(
            select(StoryBankEntry).where(
                StoryBankEntry.id == story_id,
                StoryBankEntry.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Story not found")

    for field_name in ("title", "situation", "task", "action", "result", "tags"):
        val = getattr(payload, field_name)
        if val is not None:
            setattr(entry, field_name, val)

    await db.commit()
    await db.refresh(entry)
    return entry


@router.delete("/{story_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_story(
    story_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    entry = (
        await db.execute(
            select(StoryBankEntry).where(
                StoryBankEntry.id == story_id,
                StoryBankEntry.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Story not found")

    await db.delete(entry)
    await db.commit()

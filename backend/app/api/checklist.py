import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.db.models import StudyChecklistItem, User
from app.db.session import get_db
from app.schemas.analytics import ChecklistItemResponse, ChecklistUpdateRequest

router = APIRouter(prefix="/checklist", tags=["checklist"])


@router.get("", response_model=list[ChecklistItemResponse])
async def list_checklist_items(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    role: str | None = None,
) -> list[StudyChecklistItem]:
    filters = [StudyChecklistItem.user_id == current_user.id]
    if role and role.strip():
        filters.append(func.lower(StudyChecklistItem.target_role) == role.strip().lower())

    stmt = (
        select(StudyChecklistItem)
        .where(*filters)
        .order_by(StudyChecklistItem.is_completed.asc(), StudyChecklistItem.created_at.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


@router.patch("/{item_id}", response_model=ChecklistItemResponse)
async def update_checklist_item(
    item_id: uuid.UUID,
    payload: ChecklistUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StudyChecklistItem:
    item = (
        await db.execute(
            select(StudyChecklistItem).where(
                StudyChecklistItem.id == item_id,
                StudyChecklistItem.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Checklist item not found",
        )

    item.is_completed = payload.is_completed
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_checklist_item(
    item_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    item = (
        await db.execute(
            select(StudyChecklistItem).where(
                StudyChecklistItem.id == item_id,
                StudyChecklistItem.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Checklist item not found",
        )

    await db.delete(item)
    await db.commit()

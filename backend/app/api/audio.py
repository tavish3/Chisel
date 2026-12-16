import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.core.storage import storage_provider
from app.db.models import InterviewSession, SessionTurn, User
from app.db.session import get_db

router = APIRouter(prefix="/audio", tags=["audio"])


@router.get("/{session_id}/{turn_index}")
async def get_turn_audio(
    session_id: uuid.UUID,
    turn_index: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    """Serve disk-remuxed turn .webm audio with ownership enforcement and HTTP Range (206)."""
    sess = (
        await db.execute(
            select(InterviewSession).where(
                InterviewSession.id == session_id,
                InterviewSession.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if sess is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    turn = (
        await db.execute(
            select(SessionTurn).where(
                SessionTurn.session_id == session_id,
                SessionTurn.turn_index == turn_index,
            )
        )
    ).scalar_one_or_none()
    if turn is None or not turn.audio_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Turn audio not found")

    try:
        abs_path = storage_provider.resolve_path(turn.audio_path)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Turn audio not found"
        ) from exc

    if not abs_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio file missing")

    return FileResponse(path=abs_path, media_type="audio/webm")

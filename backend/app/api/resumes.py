import logging
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.core.storage import storage_provider
from app.db.models import Resume, User
from app.db.session import get_db
from app.schemas.session import ResumeResponse
from app.services.document_parser import parse_resume_bytes
from app.services.gemini_client import format_gemini_error_message, is_rate_limit_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/resumes", tags=["resumes"])

_ALLOWED_EXTENSIONS = {".pdf", ".docx"}
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.post("/upload", response_model=ResumeResponse, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Resume:
    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only .pdf and .docx resumes are supported.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Uploaded file is empty.",
        )
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Resume file exceeds 10 MB limit.",
        )

    try:
        parsed = await parse_resume_bytes(filename, content)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        if is_rate_limit_error(exc):
            logger.warning(
                "Resume parsing hit transient Gemini error for %s: %s",
                filename,
                exc,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=format_gemini_error_message(exc, "parsing your resume"),
            ) from exc
        logger.exception("Resume parsing failed for %s", filename)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not parse this resume right now. Please try again.",
        ) from exc

    resume_id = uuid.uuid4()
    rel_path = storage_provider.save_resume(current_user.id, resume_id, filename, content)
    parsed_json = {
        "skills": parsed.skills,
        "projects": parsed.projects,
        "years_exp": parsed.years_exp,
        "summary": parsed.summary,
    }

    resume = Resume(
        id=resume_id,
        user_id=current_user.id,
        filename=filename,
        file_path=rel_path,
        parsed_json=parsed_json,
        detected_level=parsed.detected_level,
    )
    db.add(resume)
    try:
        await db.commit()
    except Exception:
        storage_provider.delete_file(rel_path)
        raise
    await db.refresh(resume)
    return resume


@router.get("", response_model=list[ResumeResponse])
async def list_resumes(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[Resume]:
    result = await db.execute(
        select(Resume)
        .where(Resume.user_id == current_user.id)
        .order_by(Resume.created_at.desc())
    )
    return list(result.scalars().all())


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resume(
    resume_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    result = await db.execute(
        select(Resume).where(Resume.id == resume_id, Resume.user_id == current_user.id)
    )
    resume = result.scalar_one_or_none()
    if resume is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")

    rel_path = resume.file_path
    await db.delete(resume)
    await db.commit()
    storage_provider.delete_file(rel_path)

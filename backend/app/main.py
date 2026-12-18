from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import func, text, update

from app.api import analytics, audio, auth, checklist, health, presets, resumes, sessions, stories
from app.core.config import settings
from app.db.models import InterviewSession
from app.db.session import async_session_maker, engine
from app.graphs.live_interview.graph import build_live_interview_graph
from app.services.tts_service import create_tts_http_client


async def recover_orphaned_evaluations() -> int:
    """Mark any session stuck in 'evaluating' for >5 minutes as 'failed'."""
    async with async_session_maker() as db:
        result = await db.execute(
            update(InterviewSession)
            .where(
                InterviewSession.status == "evaluating",
                InterviewSession.evaluating_started_at.is_not(None),
                InterviewSession.evaluating_started_at
                < func.now() - text("INTERVAL '5 minutes'"),
            )
            .values(status="failed")
        )
        await db.commit()
        return int(result.rowcount or 0)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application startup/shutdown lifecycle."""
    pool = AsyncConnectionPool(
        conninfo=settings.checkpointer_db_url,
        kwargs={"autocommit": True, "row_factory": dict_row},
        open=False,
    )
    await pool.open()
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()

    app.state.checkpointer_pool = pool
    app.state.checkpointer = checkpointer
    app.state.live_interview_graph = build_live_interview_graph(checkpointer=checkpointer)
    tts_http_client = create_tts_http_client()
    app.state.tts_http_client = tts_http_client
    await recover_orphaned_evaluations()

    try:
        yield
    finally:
        app.state.tts_http_client = None
        await tts_http_client.aclose()
        await pool.close()
        await engine.dispose()


app = FastAPI(title="Chisel API", version="0.1.0", lifespan=lifespan)
app.include_router(health.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(presets.router, prefix="/api")
app.include_router(resumes.router, prefix="/api")
app.include_router(sessions.router, prefix="/api")
app.include_router(audio.router, prefix="/api")
app.include_router(analytics.router, prefix="/api")
app.include_router(stories.router, prefix="/api")
app.include_router(checklist.router, prefix="/api")

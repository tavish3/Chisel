import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.db.models import User
from app.db.session import async_session_maker, engine

DEMO_EMAIL = "demo@studio.local"
DEMO_PASSWORD = "demo1234"
DEMO_DISPLAY_NAME = "Demo Studio"


async def ensure_demo_user(db: AsyncSession) -> User:
    """Create the demo user idempotently if it does not already exist."""
    result = await db.execute(select(User).where(User.email == DEMO_EMAIL))
    existing = result.scalar_one_or_none()
    if existing is not None:
        return existing

    demo_user = User(
        email=DEMO_EMAIL,
        password_hash=hash_password(DEMO_PASSWORD),
        display_name=DEMO_DISPLAY_NAME,
        is_demo=True,
    )
    db.add(demo_user)
    await db.commit()
    await db.refresh(demo_user)
    return demo_user


async def seed_demo() -> None:
    async with async_session_maker() as db:
        await ensure_demo_user(db)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_demo())

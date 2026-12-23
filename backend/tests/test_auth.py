import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text

from app.core.security import AUTH_COOKIE_NAME, create_access_token
from app.db.models import User
from app.db.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, ensure_demo_user
from app.db.session import async_session_maker, engine
from app.main import app


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


async def _delete_user_by_email(email: str) -> None:
    async with async_session_maker() as db:
        await db.execute(delete(User).where(User.email == email))
        await db.commit()


@pytest.mark.asyncio
async def test_health_endpoint() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "connected"}


@pytest.mark.asyncio
async def test_schema_tables_and_indexes_exist() -> None:
    expected_tables = {
        "users",
        "resumes",
        "interview_sessions",
        "session_turns",
        "session_reports",
        "story_bank_entries",
        "study_checklist_items",
    }
    expected_indexes = {
        "ix_interview_sessions_user_eval_created",
        "ix_interview_sessions_user_role_created",
        "ix_interview_sessions_user_status",
        "ix_interview_sessions_user_round",
    }
    async with async_session_maker() as db:
        table_rows = await db.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public'"
            )
        )
        tables = {row[0] for row in table_rows.fetchall()}

        index_rows = await db.execute(
            text(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = 'public' AND tablename = 'interview_sessions'"
            )
        )
        indexes = {row[0] for row in index_rows.fetchall()}

        constraint_rows = await db.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conname = 'uq_session_turns_session_turn_index'"
            )
        )
        constraints = {row[0] for row in constraint_rows.fetchall()}

    assert expected_tables.issubset(tables)
    assert expected_indexes.issubset(indexes)
    assert "uq_session_turns_session_turn_index" in constraints


@pytest.mark.asyncio
async def test_unauthenticated_me_returns_401() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/auth/me")
        assert resp.status_code == 401

        bad_bearer = await client.get(
            "/api/auth/me", headers={"Authorization": "Bearer not-a-valid-jwt"}
        )
        assert bad_bearer.status_code == 401


@pytest.mark.asyncio
async def test_register_login_cookie_bearer_and_logout() -> None:
    email = f"phase1-{uuid.uuid4().hex[:10]}@example.com"
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Register -> 201 + HttpOnly SameSite=Lax cookie
            reg_resp = await client.post(
                "/api/auth/register",
                json={
                    "email": email,
                    "password": "strongpassword123",
                    "display_name": "Phase One Tester",
                },
            )
            assert reg_resp.status_code == 201
            reg_data = reg_resp.json()
            assert reg_data["email"] == email
            assert reg_data["display_name"] == "Phase One Tester"
            assert "is_demo" not in reg_data
            assert AUTH_COOKIE_NAME in reg_resp.cookies

            set_cookie_header = reg_resp.headers.get("set-cookie", "")
            assert "HttpOnly" in set_cookie_header
            assert "samesite=lax" in set_cookie_header.lower()

            # Duplicate email -> 409
            dup_resp = await client.post(
                "/api/auth/register",
                json={
                    "email": email,
                    "password": "strongpassword123",
                    "display_name": "Duplicate",
                },
            )
            assert dup_resp.status_code == 409

            # Cookie auth on /api/auth/me
            me_cookie = await client.get("/api/auth/me")
            assert me_cookie.status_code == 200
            assert me_cookie.json()["id"] == reg_data["id"]

            # Logout clears cookie -> 401 afterwards
            logout_resp = await client.post("/api/auth/logout")
            assert logout_resp.status_code == 200
            assert logout_resp.json() == {"status": "logged_out"}

            me_after_logout = await client.get("/api/auth/me")
            assert me_after_logout.status_code == 401

            # Wrong password -> 401
            bad_login = await client.post(
                "/api/auth/login",
                json={"email": email, "password": "wrong-password"},
            )
            assert bad_login.status_code == 401

            # Login -> 200 + cookie
            login_resp = await client.post(
                "/api/auth/login",
                json={"email": email, "password": "strongpassword123"},
            )
            assert login_resp.status_code == 200
            assert login_resp.json()["email"] == email
            assert "is_demo" not in login_resp.json()
            assert AUTH_COOKIE_NAME in login_resp.cookies

            # Bearer header auth on /api/auth/me without cookies
            token = create_access_token(uuid.UUID(reg_data["id"]))
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as bearer_client:
                me_bearer = await bearer_client.get(
                    "/api/auth/me",
                    headers={"Authorization": f"Bearer {token}"},
                )
            assert me_bearer.status_code == 200
            assert me_bearer.json()["id"] == reg_data["id"]
    finally:
        await _delete_user_by_email(email)


@pytest.mark.asyncio
async def test_seeded_demo_user_login_and_idempotent_seed() -> None:
    async with async_session_maker() as db:
        first = await ensure_demo_user(db)
        second = await ensure_demo_user(db)
        assert first.id == second.id

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        removed_endpoint = await client.post("/api/auth/demo")
        assert removed_endpoint.status_code == 404

        demo_pw_login = await client.post(
            "/api/auth/login",
            json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD},
        )
        assert demo_pw_login.status_code == 200
        demo_data = demo_pw_login.json()
        assert demo_data["email"] == DEMO_EMAIL
        assert "is_demo" not in demo_data
        assert AUTH_COOKIE_NAME in demo_pw_login.cookies

        me_resp = await client.get("/api/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == DEMO_EMAIL
        assert "is_demo" not in me_resp.json()

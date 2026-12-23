import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.security import create_access_token, hash_password
from app.db.models import InterviewSession, SessionTurn, StudyChecklistItem, User
from app.db.session import async_session_maker, engine
from app.main import app
from app.schemas.story_bank import AutoStarStoryOutput


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


@asynccontextmanager
async def _authed_clients():
    email_a = f"phase5-stories-a-{uuid.uuid4().hex[:10]}@example.com"
    email_b = f"phase5-stories-b-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user_a = User(
            email=email_a,
            password_hash=hash_password("testpassword123"),
            display_name="Story Tester A",
        )
        user_b = User(
            email=email_b,
            password_hash=hash_password("testpassword123"),
            display_name="Story Tester B",
        )
        db.add_all([user_a, user_b])
        await db.commit()
        await db.refresh(user_a)
        await db.refresh(user_b)
        uid_a, uid_b = user_a.id, user_b.id

    tok_a = create_access_token(uid_a)
    tok_b = create_access_token(uid_b)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tok_a}"},
        ) as client_a:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {tok_b}"},
            ) as client_b:
                yield client_a, client_b, uid_a, uid_b
    finally:
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id.in_([uid_a, uid_b])))
            await db.commit()


@pytest.mark.asyncio
async def test_story_bank_crud_auto_star_tag_filter_and_ownership() -> None:
    async with _authed_clients() as (client_a, client_b, uid_a, uid_b):
        # Seed turn owned by User A and turn owned by User B
        async with async_session_maker() as db:
            sess_a = InterviewSession(
                user_id=uid_a,
                target_role="Backend Engineer",
                title="Backend Engineer — Behavioral",
                status="completed",
                modality="text",
                eval_mode="coach",
                round_type="behavioral",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="senior",
                question_plan=[
                    {
                        "index": 0,
                        "question": "Tell me about resolving a production bottleneck.",
                        "competency": "Ownership & Action",
                        "target_depth": 4,
                    }
                ],
            )
            sess_b = InterviewSession(
                user_id=uid_b,
                target_role="Product Manager",
                title="PM — Behavioral",
                status="completed",
                modality="text",
                eval_mode="exam",
                round_type="behavioral",
                persona="bar_raiser",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
            )
            db.add_all([sess_a, sess_b])
            await db.flush()

            turn_a_cand = SessionTurn(
                session_id=sess_a.id,
                turn_index=1,
                phase="core",
                question_index=0,
                speaker="candidate",
                action_type="answer",
                transcript=(
                    "Our checkout latency spiked to 2s; I profiled Postgres and added partial "
                    "indexes cutting p99 to 120ms."
                ),
            )
            turn_a_int = SessionTurn(
                session_id=sess_a.id,
                turn_index=0,
                phase="core",
                question_index=0,
                speaker="interviewer",
                action_type="question",
                transcript="Tell me about resolving a production bottleneck.",
            )
            turn_b_cand = SessionTurn(
                session_id=sess_b.id,
                turn_index=0,
                phase="core",
                question_index=0,
                speaker="candidate",
                action_type="answer",
                transcript="Private story owned by User B.",
            )
            db.add_all([turn_a_cand, turn_a_int, turn_b_cand])
            await db.commit()
            turn_a_id = turn_a_cand.id
            turn_a_int_id = turn_a_int.id
            turn_b_id = turn_b_cand.id

        # 1. Incomplete manual story -> 422
        bad_manual = await client_a.post(
            "/api/stories", json={"title": "Incomplete", "situation": "Only S"}
        )
        assert bad_manual.status_code == 422

        # 2. Manual story creation -> 201
        manual_resp = await client_a.post(
            "/api/stories",
            json={
                "title": "Cross-Team API Contract Alignment",
                "situation": "Two teams disagreed on breaking schema versioning.",
                "task": "Ship v2 billing webhooks without breaking legacy consumers.",
                "action": "Proposed dual-write adapter and negotiated a 30-day deprecation window.",
                "result": "Zero downtime across 14 enterprise clients.",
                "tags": ["conflict", "cross-team-conflict", "leadership"],
            },
        )
        assert manual_resp.status_code == 201
        manual_id = manual_resp.json()["id"]

        # 3. Ownership check on source_turn_id (User A cannot capture User B's turn)
        steal_resp = await client_a.post(
            "/api/stories", json={"source_turn_id": str(turn_b_id)}
        )
        assert steal_resp.status_code == 404

        # Interviewer turn rejected with 422
        int_resp = await client_a.post(
            "/api/stories", json={"source_turn_id": str(turn_a_int_id)}
        )
        assert int_resp.status_code == 422

        # 4. Auto-STAR capture from User A's candidate turn via gemini-3.5-flash-lite
        mock_star = AutoStarStoryOutput(
            title="Checkout Latency Partial Index Fix",
            situation="Checkout p99 latency spiked to 2 seconds during peak traffic.",
            task="Identify the database bottleneck and restore sub-200ms latency.",
            action="Profiled slow queries in Postgres and deployed targeted partial indexes.",
            result="Reduced p99 checkout latency from 2s to 120ms.",
            tags=["ownership", "scalability", "tell-me-about-a-time"],
        )
        with patch(
            "app.api.stories.ainvoke_with_retry",
            new=AsyncMock(return_value=mock_star),
        ) as mock_llm:
            auto_resp = await client_a.post(
                "/api/stories", json={"source_turn_id": str(turn_a_id)}
            )
        assert auto_resp.status_code == 201
        assert mock_llm.await_args.kwargs["thinking_level"] == "low"
        assert "<candidate_answer>" in mock_llm.await_args.args[0][1].content
        auto_data = auto_resp.json()
        assert auto_data["source_turn_id"] == str(turn_a_id)
        assert "ownership" in auto_data["tags"]

        # Duplicate capture of same source_turn_id -> 409 without re-invoking LLM
        with patch(
            "app.api.stories.ainvoke_with_retry",
            new=AsyncMock(),
        ) as mock_dup_llm:
            dup_resp = await client_a.post(
                "/api/stories", json={"source_turn_id": str(turn_a_id)}
            )
        assert dup_resp.status_code == 409
        assert mock_dup_llm.await_count == 0

        # 5. Tag filtering (case-insensitive)
        by_tag = await client_a.get("/api/stories", params={"tag": "OWNERSHIP"})
        assert by_tag.status_code == 200
        assert [s["id"] for s in by_tag.json()] == [auto_data["id"]]

        # 6. Patch, ownership isolation, and delete
        assert (
            await client_b.patch(f"/api/stories/{manual_id}", json={"title": "Hijacked"})
        ).status_code == 404
        patch_resp = await client_a.patch(
            f"/api/stories/{manual_id}",
            json={"result": "Zero downtime across 18 enterprise clients."},
        )
        assert patch_resp.status_code == 200
        assert "18 enterprise clients" in patch_resp.json()["result"]

        assert (await client_b.delete(f"/api/stories/{manual_id}")).status_code == 404
        assert (await client_a.delete(f"/api/stories/{manual_id}")).status_code == 204
        assert len((await client_a.get("/api/stories")).json()) == 1


@pytest.mark.asyncio
async def test_checklist_list_filter_patch_delete_and_ownership() -> None:
    async with _authed_clients() as (client_a, client_b, uid_a, _uid_b):
        async with async_session_maker() as db:
            item_be = StudyChecklistItem(
                user_id=uid_a,
                target_role="Backend Engineer",
                topic="Caching",
                action_item="Review Redis singleflight stampede mitigation.",
                is_completed=False,
            )
            item_pm = StudyChecklistItem(
                user_id=uid_a,
                target_role="Product Manager",
                topic="Metrics",
                action_item="Practice funnel metric trees.",
                is_completed=False,
            )
            db.add_all([item_be, item_pm])
            await db.commit()
            id_be, id_pm = item_be.id, item_pm.id

        all_items = await client_a.get("/api/checklist")
        assert all_items.status_code == 200
        assert len(all_items.json()) == 2

        be_items = await client_a.get("/api/checklist", params={"role": "backend engineer"})
        assert be_items.status_code == 200
        assert [i["id"] for i in be_items.json()] == [str(id_be)]

        # User B cannot see, patch, or delete User A's checklist items
        assert (await client_b.get("/api/checklist")).json() == []
        assert (
            await client_b.patch(f"/api/checklist/{id_be}", json={"is_completed": True})
        ).status_code == 404
        assert (await client_b.delete(f"/api/checklist/{id_be}")).status_code == 404

        patched = await client_a.patch(f"/api/checklist/{id_be}", json={"is_completed": True})
        assert patched.status_code == 200
        assert patched.json()["is_completed"] is True

        assert (await client_a.delete(f"/api/checklist/{id_pm}")).status_code == 204
        remaining = (await client_a.get("/api/checklist")).json()
        assert [i["id"] for i in remaining] == [str(id_be)]


@pytest.mark.asyncio
async def test_story_auto_star_maps_gemini_503_to_clean_retryable_503() -> None:
    async with _authed_clients() as (client_a, _client_b, uid_a, _uid_b):
        async with async_session_maker() as db:
            sess = InterviewSession(
                user_id=uid_a,
                target_role="Backend Engineer",
                title="BE — Technical",
                status="completed",
                modality="text",
                eval_mode="exam",
                round_type="technical",
                persona="friendly_peer",
                company_style="none",
                candidate_level="mid",
                target_level="mid",
            )
            db.add(sess)
            await db.flush()
            turn = SessionTurn(
                session_id=sess.id,
                turn_index=0,
                phase="core",
                question_index=0,
                speaker="candidate",
                action_type="answer",
                transcript="Built a distributed lock with Redis.",
            )
            db.add(turn)
            await db.commit()
            turn_id = turn.id

        class ServiceUnavailableError(Exception):
            status_code = 503

        with patch(
            "app.api.stories.ainvoke_with_retry",
            new=AsyncMock(side_effect=ServiceUnavailableError("{'error': {'code': 503}}")),
        ):
            resp = await client_a.post(
                "/api/stories",
                json={"source_turn_id": str(turn_id)},
            )
        assert resp.status_code == 503
        detail = resp.json()["detail"]
        assert "temporarily unavailable" in detail.lower()
        assert "{'error'" not in detail

        with patch(
            "app.api.stories.ainvoke_with_retry",
            new=AsyncMock(side_effect=RuntimeError("internal secret traceback")),
        ):
            err_resp = await client_a.post(
                "/api/stories",
                json={"source_turn_id": str(turn_id)},
            )
        assert err_resp.status_code == 502
        assert "internal secret" not in err_resp.json()["detail"]

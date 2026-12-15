import io
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document
from httpx import ASGITransport, AsyncClient
from langchain_google_genai.chat_models import GoogleRateLimitError
from sqlalchemy import delete

from app.core.security import create_access_token, hash_password
from app.core.storage import storage_provider
from app.db.models import User
from app.db.session import async_session_maker, engine
from app.main import app
from app.services.document_parser import GapAnalysisOutput, ParsedResume
from app.services.gemini_client import (
    MODEL_FLASH,
    MODEL_HYDROGEN,
    ainvoke_with_retry_and_fallback,
    get_chat_model,
)


@pytest.fixture(autouse=True)
async def dispose_engine_per_test():
    yield
    await engine.dispose()


@asynccontextmanager
async def _authed_client():
    email = f"phase2-setup-{uuid.uuid4().hex[:10]}@example.com"
    async with async_session_maker() as db:
        user = User(
            email=email,
            password_hash=hash_password("testpassword123"),
            display_name="Setup Tester",
            is_demo=False,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        user_id = user.id

    token = create_access_token(user_id)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            yield client, user_id
    finally:
        async with async_session_maker() as db:
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()


def _make_docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_presets_endpoint_requires_auth_and_returns_spec_configs() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        unauth = await anon.get("/api/presets")
        assert unauth.status_code == 401

    async with _authed_client() as (client, _user_id):
        resp = await client.get("/api/presets")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["presets"]) == 6
        assert len(data["personas"]) == 4
        assert len(data["company_styles"]) == 5
        assert len(data["round_types"]) == 4
        assert len(data["length_presets"]) == 3

        rounds = {r["id"]: r for r in data["round_types"]}
        assert rounds["behavioral"]["conciseness_window_sec"] == 120
        assert rounds["technical"]["conciseness_window_sec"] == 120
        assert rounds["case_study"]["conciseness_window_sec"] == 150
        assert rounds["hr_culture"]["conciseness_window_sec"] == 75
        assert rounds["behavioral"]["rubric_pillars"] == [
            "Situation Clarity",
            "Ownership & Action",
            "Measurable Impact",
            "Structure (STAR)",
            "Self-Awareness",
        ]


@pytest.mark.asyncio
async def test_resume_upload_docx_pdf_list_delete_and_ownership() -> None:
    async with _authed_client() as (client_a, _uid_a):
        async with _authed_client() as (client_b, _uid_b):
            docx_bytes = _make_docx_bytes(
                "Alex Rivera\nSenior Backend Engineer\nBuilt Python FastAPI microservices."
            )
            mock_parsed = ParsedResume(
                skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
                projects=["Built high-throughput FastAPI billing API handling 5k req/s."],
                years_exp=5.5,
                summary="Senior backend engineer specializing in Python and Postgres.",
                detected_level="senior",
            )

            with patch(
                "app.services.document_parser.ainvoke_with_retry_and_fallback",
                new=AsyncMock(return_value=mock_parsed),
            ) as mock_llm:
                up_resp = await client_a.post(
                    "/api/resumes/upload",
                    files={
                        "file": (
                            "resume.docx",
                            docx_bytes,
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        )
                    },
                )
            assert up_resp.status_code == 201
            assert mock_llm.await_count == 1
            created = up_resp.json()
            assert created["detected_level"] == "senior"
            assert created["parsed_json"]["skills"] == ["Python", "FastAPI", "PostgreSQL", "Docker"]
            resume_id = created["id"]

            # PDF multimodal upload path sends application/pdf block directly
            with patch(
                "app.services.document_parser.ainvoke_with_retry_and_fallback",
                new=AsyncMock(return_value=mock_parsed),
            ) as mock_pdf_llm:
                pdf_resp = await client_a.post(
                    "/api/resumes/upload",
                    files={"file": ("cv.pdf", b"%PDF-1.4 fake pdf bytes", "application/pdf")},
                )
            assert pdf_resp.status_code == 201
            pdf_id = pdf_resp.json()["id"]
            sent_msg = mock_pdf_llm.await_args.args[1][0]
            assert any(
                isinstance(block, dict) and block.get("mime_type") == "application/pdf"
                for block in sent_msg.content
            )

            # Unsupported file extension -> 422
            bad_ext = await client_a.post(
                "/api/resumes/upload",
                files={"file": ("notes.txt", b"hello", "text/plain")},
            )
            assert bad_ext.status_code == 422

            # User B cannot see or delete User A's resume
            list_b = await client_b.get("/api/resumes")
            assert list_b.status_code == 200
            assert all(r["id"] != resume_id for r in list_b.json())

            del_b = await client_b.delete(f"/api/resumes/{resume_id}")
            assert del_b.status_code == 404

            # User A lists and deletes both resumes cleanly
            list_a = await client_a.get("/api/resumes")
            assert len(list_a.json()) == 2

            del_a1 = await client_a.delete(f"/api/resumes/{resume_id}")
            del_a2 = await client_a.delete(f"/api/resumes/{pdf_id}")
            assert del_a1.status_code == 204
            assert del_a2.status_code == 204
            assert not list(storage_provider.base_dir.glob(f"resumes/*/{resume_id}_*"))


@pytest.mark.asyncio
async def test_session_creation_validation_guards_and_gap_analysis() -> None:
    base_payload = {
        "modality": "text",
        "eval_mode": "coach",
        "round_type": "technical",
        "persona": "friendly_peer",
        "company_style": "none",
        "candidate_level": "fresher",
        "target_level": "mid",
        "adaptive_difficulty": True,
        "length_preset": "sprint_10m",
        "time_limit_sec": None,
        "think_time_sec": 6,
    }

    async with _authed_client() as (client, _uid):
        # 1. All 5 context inputs empty -> 422
        empty_ctx = await client.post("/api/sessions", json=base_payload)
        assert empty_ctx.status_code == 422

        # 2. time_limit_sec set in Text Mode -> 422
        bad_text_timer = await client.post(
            "/api/sessions",
            json={**base_payload, "topic": "FastAPI", "time_limit_sec": 120},
        )
        assert bad_text_timer.status_code == 422

        # 3. think_time_sec outside 5..10 -> 422
        bad_think_low = await client.post(
            "/api/sessions",
            json={**base_payload, "topic": "FastAPI", "think_time_sec": 4},
        )
        bad_think_high = await client.post(
            "/api/sessions",
            json={**base_payload, "topic": "FastAPI", "think_time_sec": 11},
        )
        assert bad_think_low.status_code == 422
        assert bad_think_high.status_code == 422

        # 4. Distinct candidate_level vs target_level enums
        bad_cand_enum = await client.post(
            "/api/sessions",
            json={**base_payload, "topic": "FastAPI", "candidate_level": "intern"},
        )
        bad_target_enum = await client.post(
            "/api/sessions",
            json={**base_payload, "topic": "FastAPI", "target_level": "fresher"},
        )
        assert bad_cand_enum.status_code == 422
        assert bad_target_enum.status_code == 422

        # 5. Resume + JD cross-referencing + deterministic role/title fallback
        docx_bytes = _make_docx_bytes("Built React and Python APIs.")
        parsed_resume = ParsedResume(
            skills=["Python", "React"],
            projects=["Realtime dashboard"],
            years_exp=0.5,
            summary="Early-career fullstack dev.",
            detected_level="fresher",
        )
        with patch(
            "app.services.document_parser.ainvoke_with_retry_and_fallback",
            new=AsyncMock(return_value=parsed_resume),
        ):
            up = await client.post(
                "/api/resumes/upload",
                files={"file": ("cv.docx", docx_bytes, "application/octet-stream")},
            )
        resume_id = up.json()["id"]

        gap_mock = GapAnalysisOutput(
            matched_skills=["Python"],
            missing_jd_skills=["Kubernetes"],
            claimed_projects_to_probe=["Realtime dashboard"],
            stretch_gap_summary="Strong Python base; probe distributed infra.",
            custom_vocab=["Python", "Kubernetes", "gRPC"],
        )

        with (
            patch(
                "app.services.document_parser.ainvoke_with_retry_and_fallback",
                new=AsyncMock(return_value=gap_mock),
            ),
            patch(
                "app.api.sessions.ainvoke_with_retry_and_fallback",
                new=AsyncMock(side_effect=RuntimeError("LLM unavailable")),
            ),
        ):
            created_resp = await client.post(
                "/api/sessions",
                json={
                    **base_payload,
                    "preset_id": "nodejs-backend",
                    "jd_text": "Looking for Python and Kubernetes experience.",
                    "resume_id": resume_id,
                },
            )
        assert created_resp.status_code == 201
        created = created_resp.json()
        assert created["status"] == "setup"
        assert created["target_role"] == "Backend Engineer"

        detail_resp = await client.get(f"/api/sessions/{created['session_id']}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["stretch_role_coaching"] is True
        assert detail["warmup_enabled"] is False
        assert detail["context_brief"]["missing_jd_skills"] == ["Kubernetes"]

        # Cleanup uploaded resume file
        await client.delete(f"/api/resumes/{resume_id}")


@pytest.mark.asyncio
async def test_gemini_client_guardrails_backoff_and_fallback() -> None:
    hydrogen = get_chat_model(MODEL_HYDROGEN)
    assert hydrogen.temperature is None
    assert hydrogen.top_p is None
    assert hydrogen.top_k is None
    assert hydrogen.max_output_tokens is None
    assert hydrogen.thinking_budget is None

    with pytest.raises(ValueError, match="minimal"):
        get_chat_model(MODEL_HYDROGEN, thinking_level="minimal")

    calls: list[str] = []

    class FakeRunnable:
        def __init__(self, model_name: str) -> None:
            self.model_name = model_name

        async def ainvoke(self, _messages):
            calls.append(self.model_name)
            if self.model_name == MODEL_FLASH:
                raise GoogleRateLimitError("429 RESOURCE_EXHAUSTED")
            return "fallback-ok"

    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    class FakeModel:
        def __init__(self, model_name: str) -> None:
            self.model_name = model_name

        def with_structured_output(self, _schema, method="json_schema"):
            assert method == "json_schema"
            return FakeRunnable(self.model_name)

    with (
        patch(
            "app.services.gemini_client.get_chat_model",
            side_effect=lambda m, thinking_level=None: FakeModel(m),
        ),
        patch("app.services.gemini_client.asyncio.sleep", side_effect=fake_sleep),
    ):
        result = await ainvoke_with_retry_and_fallback(
            MODEL_FLASH,
            ["hello"],
            structured_schema=GapAnalysisOutput,
        )

    assert result == "fallback-ok"
    assert sleep_delays == [2.0, 4.0, 8.0]
    assert calls == [MODEL_FLASH, MODEL_FLASH, MODEL_FLASH, MODEL_FLASH, "gemini-3.5-flash-lite"]

import base64
import io
import logging
import re
from pathlib import Path
from typing import Literal

from docx import Document
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.services.gemini_client import UNTRUSTED_XML_BOUNDARY, ainvoke_with_retry

logger = logging.getLogger(__name__)

_TECH_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9.+#/-]{1,24}\b")


class ParsedResume(BaseModel):
    """Flat structured output extracted from PDF or DOCX resumes."""

    skills: list[str]
    projects: list[str]
    years_exp: float = Field(ge=0.0, le=60.0)
    summary: str
    detected_level: Literal[
        "fresher",
        "junior",
        "mid",
        "senior",
        "lead",
        "career_switcher",
    ]


class GapAnalysisOutput(BaseModel):
    """Flat structured output for Resume + JD cross-referencing."""

    matched_skills: list[str]
    missing_jd_skills: list[str]
    claimed_projects_to_probe: list[str]
    stretch_gap_summary: str
    custom_vocab: list[str]


def extract_docx_text(content: bytes) -> str:
    """Extract paragraph and table text from a .docx byte payload."""
    doc = Document(io.BytesIO(content))
    chunks: list[str] = []

    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            chunks.append(text)

    for table in doc.tables:
        for row in table.rows:
            row_cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if row_cells:
                chunks.append(" | ".join(row_cells))

    extracted = "\n".join(chunks).strip()
    if not extracted:
        raise ValueError("The uploaded .docx file appears to contain no readable text.")
    return extracted


async def parse_resume_bytes(filename: str, content: bytes) -> ParsedResume:
    """Parse a .pdf (multimodal Flash-Lite) or .docx (python-docx + Flash-Lite)."""
    ext = Path(filename).suffix.lower()
    system_prompt = (
        "Extract structured career profile details from the provided resume.\n"
        "Return concise skills (technical tools, languages, frameworks, methodologies), "
        "notable projects (each as one clear sentence naming the project, stack, and outcome), "
        "estimated total years of professional experience (0.0 if student/fresher), "
        "a 2-3 sentence summary, and detected_level strictly from: "
        "fresher, junior, mid, senior, lead, career_switcher.\n"
        f"{UNTRUSTED_XML_BOUNDARY}"
    )

    if ext == ".pdf":
        pdf_b64 = base64.b64encode(content).decode("utf-8")
        message = HumanMessage(
            content=[
                {
                    "type": "text",
                    "text": (
                        "<candidate_resume>Attached PDF resume for structured extraction."
                        "</candidate_resume>"
                    ),
                },
                {
                    "type": "file",
                    "source_type": "base64",
                    "mime_type": "application/pdf",
                    "data": pdf_b64,
                },
            ]
        )
    elif ext == ".docx":
        extracted_text = extract_docx_text(content)
        message = HumanMessage(
            content=f"<candidate_resume>\n{extracted_text}\n</candidate_resume>"
        )
    else:
        raise ValueError("Unsupported resume format. Only .pdf and .docx are accepted.")

    parsed: ParsedResume = await ainvoke_with_retry(
        [SystemMessage(content=system_prompt), message],
        thinking_level="low",
        structured_schema=ParsedResume,
    )
    return parsed


def _extract_vocab_tokens(*texts: str | None, limit: int = 35) -> list[str]:
    seen: set[str] = set()
    vocab: list[str] = []
    for raw in texts:
        if not raw:
            continue
        for token in _TECH_TOKEN_RE.findall(raw):
            cleaned = token.strip(".,;:()[]{}")
            if len(cleaned) < 2:
                continue
            key = cleaned.lower()
            is_tech = any(ch.isupper() or ch in ".+#/" or ch.isdigit() for ch in cleaned)
            if key not in seen and is_tech:
                seen.add(key)
                vocab.append(cleaned)
                if len(vocab) >= limit:
                    return vocab
    return vocab


async def build_gap_analysis(
    resume_json: dict | None,
    jd_text: str | None,
    topic: str | None = None,
    custom_description: str | None = None,
) -> dict:
    """Build context_brief containing GapAnalysis fields and custom_vocab[]."""
    cleaned_jd = (jd_text or "").strip()
    if resume_json and cleaned_jd:
        system_prompt = (
            "Cross-reference the candidate resume summary against the target job description.\n"
            "Identify:\n"
            "- matched_skills: skills/technologies present in both resume and JD\n"
            "- missing_jd_skills: key JD requirements missing or weak on the resume\n"
            "- claimed_projects_to_probe: specific resume projects/claims worth deep probing\n"
            "- stretch_gap_summary: 2-3 sentence summary of fit and key gaps to test\n"
            "- custom_vocab: up to 30 technical terms, acronyms, and proper nouns from "
            "the JD and resume\n"
            f"{UNTRUSTED_XML_BOUNDARY}"
        )
        prompt = (
            f"<candidate_resume>\n{resume_json}\n</candidate_resume>\n\n"
            f"<job_description>\n{cleaned_jd[:6000]}\n</job_description>"
        )
        try:
            gap: GapAnalysisOutput = await ainvoke_with_retry(
                [SystemMessage(content=system_prompt), HumanMessage(content=prompt)],
                thinking_level="medium",
                structured_schema=GapAnalysisOutput,
            )
            return gap.model_dump()
        except Exception as exc:
            logger.warning("Gap analysis LLM call failed, falling back deterministically: %s", exc)

    resume_skills = [str(s) for s in (resume_json or {}).get("skills", [])]
    resume_projects = [str(p) for p in (resume_json or {}).get("projects", [])]

    matched_skills: list[str] = []
    missing_jd_skills: list[str] = []
    if resume_skills and cleaned_jd:
        jd_lower = cleaned_jd.lower()
        for skill in resume_skills:
            if skill.lower() in jd_lower:
                matched_skills.append(skill)

    vocab_seed: list[str] = []
    seen: set[str] = set()
    extracted_tokens = _extract_vocab_tokens(cleaned_jd, topic, custom_description)
    for item in [*resume_skills[:20], *extracted_tokens]:
        low = item.lower()
        if low not in seen:
            seen.add(low)
            vocab_seed.append(item)
        if len(vocab_seed) >= 35:
            break

    return {
        "matched_skills": matched_skills,
        "missing_jd_skills": missing_jd_skills,
        "claimed_projects_to_probe": resume_projects[:5],
        "stretch_gap_summary": (
            f"Focus on resume depth ({len(resume_projects)} projects) and role expectations."
            if resume_json
            else ""
        ),
        "custom_vocab": vocab_seed,
    }

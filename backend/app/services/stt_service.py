import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google import genai

from app.core.config import settings
from app.services.gemini_client import RETRY_DELAYS_SEC, is_rate_limit_error

logger = logging.getLogger(__name__)

MODEL_TRANSCRIBE = "gemini-transcribe-1"


@dataclass(frozen=True)
class Pass2TranscriptionResult:
    """Verbatim transcript and word-level timestamps extracted from Pass 2 STT."""

    verbatim_text: str
    word_timestamps: list[dict[str, Any]]


def create_genai_client() -> genai.Client:
    """Create a v1beta google-genai client with explicit API key from settings."""
    return genai.Client(
        api_key=settings.gemini_api_key,
        http_options={"api_version": "v1beta"},
    )


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def parse_offset_ms(offset: str | int | float | None) -> int:
    """Parse Gemini WordInfo offset string (e.g. '0.120s', '120ms') into integer milliseconds."""
    if offset is None:
        return 0
    if isinstance(offset, int):
        return max(0, offset)
    if isinstance(offset, float):
        return max(0, round(offset * 1000.0))

    raw = str(offset).strip().lower()
    if not raw:
        return 0
    if raw.endswith("ms"):
        try:
            return max(0, round(float(raw[:-2])))
        except ValueError:
            return 0
    if raw.endswith("s"):
        try:
            return max(0, round(float(raw[:-1]) * 1000.0))
        except ValueError:
            return 0
    try:
        return max(0, round(float(raw) * 1000.0))
    except ValueError:
        return 0


def extract_word_timestamps_from_response(response: Any) -> tuple[str, list[dict[str, Any]]]:
    """Extract verbatim text and UTF-8 byte-sliced word_info timestamps from STT response."""
    word_timestamps: list[dict[str, Any]] = []
    content_texts: list[str] = []

    steps = _attr(response, "steps") or []
    for step in steps:
        contents = _attr(step, "content") or []
        if not isinstance(contents, list):
            contents = [contents]
        for content in contents:
            c_text = str(_attr(content, "text") or "")
            if c_text:
                content_texts.append(c_text)
            text_bytes = c_text.encode("utf-8")
            annotations = _attr(content, "annotations") or []
            for ann in annotations:
                if _attr(ann, "type") != "word_info":
                    continue

                start_idx = _attr(ann, "start_index")
                end_idx = _attr(ann, "end_index")
                word_str = ""
                if (
                    isinstance(start_idx, int)
                    and isinstance(end_idx, int)
                    and 0 <= start_idx < end_idx <= len(text_bytes)
                ):
                    word_str = (
                        text_bytes[start_idx:end_idx].decode("utf-8", errors="replace").strip()
                    )

                if not word_str:
                    word_str = str(_attr(ann, "text") or "").strip()
                if not word_str:
                    continue

                start_ms = parse_offset_ms(_attr(ann, "start_offset"))
                end_ms = max(start_ms, parse_offset_ms(_attr(ann, "end_offset")))
                word_timestamps.append(
                    {
                        "word": word_str,
                        "start_ms": start_ms,
                        "end_ms": end_ms,
                    }
                )

    verbatim_text = str(_attr(response, "output_text") or "").strip()
    if not verbatim_text and content_texts:
        verbatim_text = " ".join(part.strip() for part in content_texts if part.strip()).strip()

    return verbatim_text, word_timestamps


async def _run_with_429_retry[T](
    op: Callable[[], Awaitable[T]],
    *,
    retry_delays: tuple[float, ...] = RETRY_DELAYS_SEC,
) -> T:
    for attempt in range(len(retry_delays) + 1):
        try:
            return await asyncio.wait_for(op(), timeout=60.0)
        except Exception as exc:
            if not is_rate_limit_error(exc) or attempt >= len(retry_delays):
                raise
            delay = retry_delays[attempt]
            logger.warning(
                "Gemini STT 429/transient error (attempt %d/%d); retrying in %.1fs",
                attempt + 1,
                len(retry_delays),
                delay,
            )
            await asyncio.sleep(delay)
    raise RuntimeError("Unreachable STT retry state")


async def _upload_audio_and_run[T](
    audio_path: Path | str,
    runner: Callable[[genai.Client, Any], Awaitable[T]],
) -> T:
    client = create_genai_client()
    # Explicit audio/webm prevents python mimetypes from guessing video/webm
    uploaded = await client.aio.files.upload(
        file=str(audio_path),
        config={"mime_type": "audio/webm"},
    )
    try:
        return await runner(client, uploaded)
    finally:
        uploaded_name = _attr(uploaded, "name")
        if uploaded_name:
            try:
                await client.aio.files.delete(name=str(uploaded_name))
            except Exception as exc:
                logger.warning("Failed to delete uploaded STT file %s: %s", uploaded_name, exc)


async def transcribe_live(
    audio_path: Path | str,
    custom_vocab: list[str] | None = None,
) -> str:
    """Pass 1 live STT using gemini-transcribe-1 with custom_vocabulary biasing."""
    clean_vocab = [str(term).strip() for term in (custom_vocab or []) if str(term).strip()][:1000]
    tx_config: dict[str, Any] = {
        "language_codes": ["en-IN"],
        "custom_vocabulary": clean_vocab,
    }

    async def _run(client: genai.Client, uploaded: Any) -> str:
        async def _call() -> Any:
            return await client.aio.interactions.create(
                model=MODEL_TRANSCRIBE,
                input=[
                    {
                        "type": "audio",
                        "uri": _attr(uploaded, "uri"),
                        "mime_type": _attr(uploaded, "mime_type") or "audio/webm",
                    }
                ],
                generation_config={"transcription_config": tx_config},
                stream=False,
            )

        resp = await _run_with_429_retry(_call)
        return str(_attr(resp, "output_text") or "").strip()

    return await _upload_audio_and_run(audio_path, _run)


async def transcribe_verbatim_with_timestamps(
    audio_path: Path | str,
) -> Pass2TranscriptionResult:
    """Pass 2 post-interview STT using verbatim mode and word timestamps (no custom_vocabulary)."""
    tx_config: dict[str, Any] = {
        "language_codes": ["en-IN"],
        "mode": {
            "type": "verbatim",
            "timestamp_granularities": ["word"],
        },
    }

    async def _run(client: genai.Client, uploaded: Any) -> Pass2TranscriptionResult:
        async def _call() -> Any:
            return await client.aio.interactions.create(
                model=MODEL_TRANSCRIBE,
                input=[
                    {
                        "type": "audio",
                        "uri": _attr(uploaded, "uri"),
                        "mime_type": _attr(uploaded, "mime_type") or "audio/webm",
                    }
                ],
                generation_config={"transcription_config": tx_config},
                stream=False,
            )

        resp = await _run_with_429_retry(_call)
        verbatim_text, word_timestamps = extract_word_timestamps_from_response(resp)
        return Pass2TranscriptionResult(
            verbatim_text=verbatim_text,
            word_timestamps=word_timestamps,
        )

    return await _upload_audio_and_run(audio_path, _run)

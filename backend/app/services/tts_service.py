import asyncio
import base64
import io
import logging
import random
import re
import wave
from dataclasses import dataclass

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

DEFAULT_RIME_TTS_URL = "https://mist.api.rime.ai/"
RIME_SAMPLE_RATE = 24000
RIME_LANG = "en"
MAX_RIME_CHUNK_CHARS = 950
FALLBACK_SPEAKER = "luna"

PERSONA_SPEAKER_MAP: dict[str, str] = {
    "friendly_peer": "blossom",
    "skeptical_hiring_manager": "gulch",
    "startup_founder": "ironwood",
    "bar_raiser": "falcon",
}

RETRY_DELAYS_SEC: tuple[float, ...] = (1.0, 2.0, 4.0)
JITTER_RANGE_SEC: tuple[float, float] = (0.1, 0.4)
TRANSIENT_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})

_SENTENCE_SEPARATORS: tuple[str, ...] = (". ", "? ", "! ", "\n")
_CLAUSE_SEPARATORS: tuple[str, ...] = (", ", "; ")
_WHITESPACE_RE = re.compile(r"\s+")


class TTSSynthesisError(RuntimeError):
    """Raised when Rime TTS fails after retries or on a non-retryable client error."""

    def __init__(self, reason: str, message: str | None = None) -> None:
        self.reason = reason
        super().__init__(message or f"TTS synthesis failed ({reason})")


@dataclass(frozen=True)
class TtsSynthesisResult:
    """Unary WAV synthesis payload returned by Rime Mist v3."""

    audio_bytes: bytes
    audio_base64: str
    mime_type: str
    speaker: str


def create_tts_http_client() -> httpx.AsyncClient:
    """Create the shared async HTTP client with Rime Mist v3 timeouts."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=5.0),
    )


def get_rime_speaker(persona: str) -> str:
    """Map a Chisel interviewer persona to its Rime Mist v3 speaker ID."""
    return PERSONA_SPEAKER_MAP.get(persona, FALLBACK_SPEAKER)


def _split_at_boundaries(
    remaining: str,
    max_chars: int,
    separators: tuple[str, ...],
) -> tuple[str, str] | None:
    window = remaining[: max_chars + 1]
    best_split: tuple[int, int] | None = None

    for sep in separators:
        idx = window.rfind(sep)
        if idx <= 0:
            continue
        if sep == "\n":
            chunk_end = idx
            rest_start = idx + 1
        else:
            chunk_end = idx + 1
            rest_start = idx + len(sep)
        if chunk_end <= max_chars and (best_split is None or chunk_end > best_split[0]):
            best_split = (chunk_end, rest_start)

    if best_split is None:
        return None
    chunk = remaining[: best_split[0]].strip()
    if not chunk:
        return None
    rest = remaining[best_split[1] :].lstrip()
    return chunk, rest


def chunk_tts_text(text: str, max_chars: int = MAX_RIME_CHUNK_CHARS) -> list[str]:
    """Split text deterministically into <= max_chars chunks for Rime's 1,000-char limit."""
    remaining = text.strip()
    if not remaining:
        return []
    if len(remaining) <= max_chars:
        return [remaining]

    chunks: list[str] = []
    while len(remaining) > max_chars:
        split = _split_at_boundaries(remaining, max_chars, _SENTENCE_SEPARATORS)
        if split is None:
            split = _split_at_boundaries(remaining, max_chars, _CLAUSE_SEPARATORS)
        if split is None:
            window = remaining[: max_chars + 1]
            last_ws: re.Match[str] | None = None
            for match in _WHITESPACE_RE.finditer(window):
                if match.start() > 0:
                    last_ws = match
            if last_ws is not None:
                chunk = remaining[: last_ws.start()].strip()
                rest = remaining[last_ws.end() :].lstrip()
                if chunk:
                    split = (chunk, rest)
        if split is None:
            split = (remaining[:max_chars], remaining[max_chars:].lstrip())

        chunk, rest = split
        chunks.append(chunk)
        remaining = rest.strip()

    if remaining:
        chunks.append(remaining)
    return chunks


def extract_pcm_from_wav(raw_wav: bytes) -> bytes:
    """Extract raw 16-bit PCM frames from a WAV chunk without calling wave.open(..., 'rb')."""
    if len(raw_wav) < 12 or raw_wav[:4] != b"RIFF" or raw_wav[8:12] != b"WAVE":
        raise TTSSynthesisError("tts_unavailable", "Rime TTS returned malformed WAV audio.")

    pos = 12
    while pos + 8 <= len(raw_wav):
        sub_id = raw_wav[pos : pos + 4]
        sub_size = int.from_bytes(raw_wav[pos + 4 : pos + 8], "little")
        data_start = pos + 8
        if sub_id == b"data":
            if (
                sub_size == 0
                or sub_size == 0xFFFFFFFF
                or data_start + sub_size > len(raw_wav)
            ):
                return raw_wav[data_start:]
            return raw_wav[data_start : data_start + sub_size]
        pos = data_start + sub_size + (sub_size % 2)

    data_offset = raw_wav.find(b"data", 12)
    if data_offset != -1 and data_offset + 8 <= len(raw_wav):
        return raw_wav[data_offset + 8 :]

    raise TTSSynthesisError("tts_unavailable", "Rime TTS returned malformed WAV audio.")


def stitch_wav_chunks(wav_chunks: list[bytes]) -> bytes:
    """Normalize and stitch 16-bit PCM WAV chunks into one 24 kHz mono WAV."""
    if not wav_chunks:
        raise TTSSynthesisError("tts_unavailable", "No WAV chunks to stitch.")

    pcm_frames = bytearray()
    for chunk in wav_chunks:
        pcm = extract_pcm_from_wav(chunk)
        pcm_frames.extend(pcm)

    if len(pcm_frames) % 2 == 1:
        del pcm_frames[-1]

    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RIME_SAMPLE_RATE)
        wf.writeframes(bytes(pcm_frames))
    return out_buf.getvalue()


async def _post_rime_chunk(
    http_client: httpx.AsyncClient,
    *,
    url: str,
    api_key: str,
    speaker: str,
    text: str,
    retry_delays: tuple[float, ...],
    jitter_range: tuple[float, float],
) -> bytes:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "audio/wav",
    }
    payload = {
        "speaker": speaker,
        "text": text,
        "samplingRate": RIME_SAMPLE_RATE,
        "lang": RIME_LANG,
    }

    for attempt in range(len(retry_delays) + 1):
        transient_reason: str | None = None
        transient_detail = ""
        try:
            response = await http_client.post(url, headers=headers, json=payload)
            status_code = response.status_code

            if status_code == 200:
                if not response.content:
                    raise TTSSynthesisError(
                        "tts_unavailable", "Rime TTS returned an empty audio payload."
                    )
                return response.content

            if status_code == 429:
                transient_reason = "rate_limited"
                transient_detail = "HTTP 429"
            elif status_code in TRANSIENT_STATUS_CODES or status_code >= 500:
                transient_reason = "tts_unavailable"
                transient_detail = f"HTTP {status_code}"
            else:
                # Non-retryable 4xx (400, 401, 402, 403, etc.) -> fail fast with 0 retries
                raise TTSSynthesisError(
                    "tts_unavailable",
                    f"Rime TTS rejected request with HTTP {status_code}.",
                )
        except httpx.TimeoutException as exc:
            transient_reason = "tts_unavailable"
            transient_detail = f"timeout: {exc}"
        except httpx.TransportError as exc:
            transient_reason = "tts_unavailable"
            transient_detail = f"transport error: {exc}"

        if attempt < len(retry_delays):
            base_delay = retry_delays[attempt]
            jitter = (
                random.uniform(jitter_range[0], jitter_range[1])
                if jitter_range[1] > 0
                else 0.0
            )
            delay = base_delay + jitter
            logger.warning(
                "Rime TTS transient failure (%s) for speaker=%s (attempt %d/%d); "
                "retrying in %.2fs",
                transient_detail,
                speaker,
                attempt + 1,
                len(retry_delays),
                delay,
            )
            await asyncio.sleep(delay)
            continue

        assert transient_reason is not None
        logger.warning(
            "Rime TTS exhausted retries (%s) for speaker=%s",
            transient_detail,
            speaker,
        )
        raise TTSSynthesisError(
            transient_reason,
            f"Rime TTS failed after retries ({transient_detail}).",
        )

    raise TTSSynthesisError("tts_unavailable", "Unreachable Rime TTS retry state.")


async def synthesize_speech(
    text: str,
    persona: str,
    *,
    action_type: str | None = None,
    client: httpx.AsyncClient | None = None,
    retry_delays: tuple[float, ...] = RETRY_DELAYS_SEC,
    jitter_range: tuple[float, float] = JITTER_RANGE_SEC,
) -> TtsSynthesisResult | None:
    """Synthesize unary 24 kHz mono WAV audio via Rime Mist v3."""
    _ = action_type  # Timeout transitions preserve the assigned persona speaker
    cleaned_text = text.strip()
    if not cleaned_text:
        return None

    api_key = (settings.rime_api_key or "").strip()
    if not api_key:
        raise TTSSynthesisError("tts_unavailable", "RIME_API_KEY is not configured.")

    tts_url = (settings.rime_tts_url or DEFAULT_RIME_TTS_URL).strip() or DEFAULT_RIME_TTS_URL
    speaker = get_rime_speaker(persona)
    chunks = chunk_tts_text(cleaned_text, max_chars=MAX_RIME_CHUNK_CHARS)

    async def _run(http_client: httpx.AsyncClient) -> bytes:
        wav_parts = [
            await _post_rime_chunk(
                http_client,
                url=tts_url,
                api_key=api_key,
                speaker=speaker,
                text=chunk,
                retry_delays=retry_delays,
                jitter_range=jitter_range,
            )
            for chunk in chunks
        ]
        return stitch_wav_chunks(wav_parts)

    if client is not None and not client.is_closed:
        audio_bytes = await _run(client)
    else:
        async with create_tts_http_client() as temp_client:
            audio_bytes = await _run(temp_client)

    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    return TtsSynthesisResult(
        audio_bytes=audio_bytes,
        audio_base64=audio_b64,
        mime_type="audio/wav",
        speaker=speaker,
    )

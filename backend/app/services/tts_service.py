import asyncio
import base64
import logging
from dataclasses import dataclass
from typing import Any

from google import genai

from app.core.config import settings
from app.services.gemini_client import RETRY_DELAYS_SEC, is_rate_limit_error
from app.services.presets import PERSONA_BY_ID

logger = logging.getLogger(__name__)

MODEL_TTS_PRIMARY = "gemini-3.8-flash-tts"
MODEL_TTS_FALLBACK = "gemini-3.8-flash-lite-tts"
TIMEOUT_TRANSITION_STYLE = "polite, smoothly interjecting"

TTS_FALLBACK_MAP: dict[str, str] = {
    MODEL_TTS_PRIMARY: MODEL_TTS_FALLBACK,
}


@dataclass(frozen=True)
class TtsSynthesisResult:
    """Unary WAV synthesis payload returned by Gemini TTS."""

    audio_bytes: bytes
    audio_base64: str
    mime_type: str
    model_used: str


def create_tts_client() -> genai.Client:
    """Create a v1beta google-genai client with explicit API key from settings."""
    return genai.Client(
        api_key=settings.gemini_api_key,
        http_options={"api_version": "v1beta"},
    )


def get_voice_and_style(persona: str, action_type: str | None = None) -> tuple[str, str]:
    """Return (persona_voice, turn_style) applying timeout transition override when needed."""
    persona_opt = PERSONA_BY_ID.get(persona) or PERSONA_BY_ID["friendly_peer"]
    style = TIMEOUT_TRANSITION_STYLE if action_type == "timeout_transition" else persona_opt.style
    return persona_opt.voice_name, style


async def synthesize_speech(
    text: str,
    persona: str,
    *,
    action_type: str | None = None,
    retry_delays: tuple[float, ...] = RETRY_DELAYS_SEC,
) -> TtsSynthesisResult | None:
    """Synthesize unary WAV audio via Gemini TTS; returns None on exhausted 429 fallback."""
    cleaned_text = text.strip()
    if not cleaned_text:
        return None

    voice, style = get_voice_and_style(persona, action_type=action_type)
    client = create_tts_client()
    current_model: str | None = settings.gemini_tts_model or MODEL_TTS_PRIMARY

    while current_model is not None:
        for attempt in range(len(retry_delays) + 1):
            try:
                interaction: Any = await asyncio.wait_for(
                    client.aio.interactions.create(
                        model=current_model,
                        stream=False,
                        input=[
                            {
                                "type": "user_input",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": cleaned_text,
                                        "annotations": [
                                            {
                                                "type": "speech_metadata",
                                                "style": style,
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                        response_format={"type": "audio"},
                        generation_config={"speech_config": [{"voice": voice}]},
                    ),
                    timeout=30.0,
                )
                output_audio = getattr(interaction, "output_audio", None)
                raw_data = getattr(output_audio, "data", None) if output_audio is not None else None
                if not raw_data:
                    raise RuntimeError(f"Gemini TTS ({current_model}) returned empty output_audio")

                if isinstance(raw_data, bytes):
                    audio_bytes = raw_data
                    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
                else:
                    audio_bytes = base64.b64decode(raw_data)
                    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")

                mime_type = str(getattr(output_audio, "mime_type", None) or "audio/wav")
                return TtsSynthesisResult(
                    audio_bytes=audio_bytes,
                    audio_base64=audio_b64,
                    mime_type=mime_type,
                    model_used=current_model,
                )
            except Exception as exc:
                if not is_rate_limit_error(exc):
                    raise
                if attempt < len(retry_delays):
                    delay = retry_delays[attempt]
                    logger.warning(
                        "Gemini TTS 429/transient error on %s (attempt %d/%d); retrying in %.1fs",
                        current_model,
                        attempt + 1,
                        len(retry_delays),
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                next_model = TTS_FALLBACK_MAP.get(current_model)
                if next_model is None:
                    logger.warning(
                        "Gemini TTS exhausted all 429 retries and fallback models (%s)",
                        current_model,
                    )
                    return None
                logger.warning(
                    "Gemini TTS exhausted on %s; falling back to %s",
                    current_model,
                    next_model,
                )
                current_model = next_model
                break

    return None

import asyncio
import logging
from typing import Any, Literal
from weakref import WeakKeyDictionary

from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import GoogleRateLimitError, GoogleTimeoutError
from pydantic import BaseModel

from app.core.config import settings

logger = logging.getLogger(__name__)

MODEL_HYDROGEN = "gemini-4-hydrogen"
MODEL_FLASH = "gemini-3.8-flash"
MODEL_FLASH_LITE = "gemini-3.5-flash-lite"

FALLBACK_MODEL_MAP: dict[str, str] = {
    MODEL_HYDROGEN: MODEL_FLASH,
    MODEL_FLASH: MODEL_FLASH_LITE,
}

RETRY_DELAYS_SEC: tuple[float, ...] = (2.0, 4.0, 8.0)

HydrogenThinkingLevel = Literal["low", "medium", "high", "xhigh"]

_LOOP_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)


def get_gemini_semaphore() -> asyncio.Semaphore:
    """Return an asyncio.Semaphore(2) scoped to the active event loop."""
    loop = asyncio.get_running_loop()
    sem = _LOOP_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(2)
        _LOOP_SEMAPHORES[loop] = sem
    return sem


def get_chat_model(
    model: str,
    thinking_level: str | None = None,
) -> ChatGoogleGenerativeAI:
    """Construct a ChatGoogleGenerativeAI client following spec guardrails.

    - Explicitly passes api_key=settings.gemini_api_key.
    - Leaves temperature, top_p, top_k, and max_output_tokens unset.
    - Sets max_retries=0 so explicit backoff and per-model 429 fallbacks control retries.
    - Never passes thinking_budget or thinking_level='minimal' to gemini-4-hydrogen.
    """
    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": settings.gemini_api_key,
        # google-genai evaluates `attempts or 5`, so 1 disables hidden SDK retries
        "max_retries": 1,
    }
    if thinking_level is not None:
        if model == MODEL_HYDROGEN and thinking_level == "minimal":
            raise ValueError("gemini-4-hydrogen does not support thinking_level='minimal'")
        kwargs["thinking_level"] = thinking_level
    return ChatGoogleGenerativeAI(**kwargs)


def get_flash_llm() -> ChatGoogleGenerativeAI:
    return get_chat_model(MODEL_FLASH)


def get_flash_lite_llm() -> ChatGoogleGenerativeAI:
    return get_chat_model(MODEL_FLASH_LITE)


def get_hydrogen_llm(
    thinking_level: HydrogenThinkingLevel = "high",
) -> ChatGoogleGenerativeAI:
    return get_chat_model(MODEL_HYDROGEN, thinking_level=thinking_level)


def is_rate_limit_error(exc: BaseException) -> bool:
    """Detect HTTP 429, transient 503 UNAVAILABLE, or request timeout errors."""
    if isinstance(exc, (GoogleRateLimitError, GoogleTimeoutError, TimeoutError)):
        return True
    for attr in ("code", "status_code"):
        if getattr(exc, attr, None) in (429, 503):
            return True
    msg = str(exc).upper()
    return (
        "429" in msg
        or "RESOURCE_EXHAUSTED" in msg
        or "503" in msg
        or "UNAVAILABLE" in msg
    )


def _attempt_timeout_sec(model_name: str) -> float:
    return 120.0 if model_name == MODEL_HYDROGEN else 20.0


async def ainvoke_with_retry_and_fallback[TModel: BaseModel](
    model_name: str,
    messages: Any,
    *,
    structured_schema: type[TModel] | None = None,
    thinking_level: str | None = None,
    use_semaphore: bool = False,
    retry_delays: tuple[float, ...] = RETRY_DELAYS_SEC,
) -> Any:
    """Invoke a Gemini model with 2s/4s/8s backoff and unified 429 model fallback."""
    current_model: str | None = model_name
    current_thinking = thinking_level

    while current_model is not None:
        llm = get_chat_model(current_model, thinking_level=current_thinking)
        runnable = (
            llm.with_structured_output(structured_schema, method="json_schema")
            if structured_schema is not None
            else llm
        )
        per_attempt_timeout = _attempt_timeout_sec(current_model)

        for attempt in range(len(retry_delays) + 1):
            try:
                if use_semaphore:
                    async with get_gemini_semaphore():
                        return await asyncio.wait_for(
                            runnable.ainvoke(messages),
                            timeout=per_attempt_timeout,
                        )
                return await asyncio.wait_for(
                    runnable.ainvoke(messages),
                    timeout=per_attempt_timeout,
                )
            except Exception as exc:
                if not is_rate_limit_error(exc):
                    raise
                if attempt < len(retry_delays):
                    delay = retry_delays[attempt]
                    logger.warning(
                        "Gemini 429 on %s (attempt %d/%d); retrying in %.1fs",
                        current_model,
                        attempt + 1,
                        len(retry_delays),
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                next_model = FALLBACK_MODEL_MAP.get(current_model)
                if next_model is None:
                    raise
                logger.warning(
                    "Gemini 429 exhausted on %s; falling back to %s",
                    current_model,
                    next_model,
                )
                current_model = next_model
                current_thinking = None
                break

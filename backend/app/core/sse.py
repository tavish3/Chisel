import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any

KEEPALIVE_INTERVAL_SEC: float = 15.0

EvaluationEvent = tuple[str, dict[str, Any]]


@dataclass
class _SessionChannel:
    history: list[EvaluationEvent] = field(default_factory=list)
    subscribers: set[asyncio.Queue[EvaluationEvent]] = field(default_factory=set)
    progress_percent: int = 0


class EvaluationEventBus:
    """In-memory per-session buffered progress history and asyncio.Queue pub/sub."""

    def __init__(self) -> None:
        self._channels: dict[str, _SessionChannel] = {}

    def _get_or_create(self, session_id: uuid.UUID | str) -> _SessionChannel:
        key = str(session_id)
        channel = self._channels.get(key)
        if channel is None:
            channel = _SessionChannel()
            self._channels[key] = channel
        return channel

    def reset_session(self, session_id: uuid.UUID | str) -> None:
        key = str(session_id)
        existing = self._channels.get(key)
        if existing is None:
            self._channels[key] = _SessionChannel()
            return
        existing.history.clear()
        existing.progress_percent = 0

    def publish(self, session_id: uuid.UUID | str, event: str, data: dict[str, Any]) -> None:
        channel = self._get_or_create(session_id)
        payload: EvaluationEvent = (event, data)
        channel.history.append(payload)
        for queue in list(channel.subscribers):
            queue.put_nowait(payload)

    def publish_progress(
        self,
        session_id: uuid.UUID | str,
        step: str,
        message: str,
        *,
        target_percent: int | None = None,
        increment: int = 15,
    ) -> None:
        channel = self._get_or_create(session_id)
        if target_percent is not None:
            pct = max(channel.progress_percent, target_percent)
        else:
            pct = min(80, max(channel.progress_percent + increment, 25))
        pct = max(0, min(99, pct))
        channel.progress_percent = pct
        self.publish(
            session_id,
            "progress",
            {
                "step": step,
                "percent": pct,
                "message": message,
            },
        )

    def subscribe(
        self, session_id: uuid.UUID | str
    ) -> tuple[list[EvaluationEvent], asyncio.Queue[EvaluationEvent]]:
        channel = self._get_or_create(session_id)
        queue: asyncio.Queue[EvaluationEvent] = asyncio.Queue()
        history_snapshot = list(channel.history)
        channel.subscribers.add(queue)
        return history_snapshot, queue

    def unsubscribe(
        self, session_id: uuid.UUID | str, queue: asyncio.Queue[EvaluationEvent]
    ) -> None:
        channel = self._channels.get(str(session_id))
        if channel is not None:
            channel.subscribers.discard(queue)


evaluation_bus = EvaluationEventBus()

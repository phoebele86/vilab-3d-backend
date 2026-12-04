import json
from collections.abc import AsyncIterator
from typing import Any

from openai import APIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.chat import ChatRequest
from app.schemas.lesson import LessonDetail
from app.services import lessons as lesson_service
from app.services import llm
from app.services.prompts import build_system_prompt

MAX_MESSAGE_CHARS = 1000
# Keeps the system prompt plus history well inside the 8192-token context of vilab-qwen.
MAX_HISTORY_MESSAGES = 12


# Carries a stable code; app.main maps it to an HTTP status and the frontend to a localized message.
class ChatError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def format_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def build_messages(request: ChatRequest, lesson: LessonDetail | None) -> list[dict[str, str]]:
    system = build_system_prompt(request.mode, request.language, lesson, request.model_key)
    history = [turn.model_dump() for turn in request.messages[-MAX_HISTORY_MESSAGES:]]
    return [{"role": "system", "content": system}, *history]


async def _relay(first: str, deltas: AsyncIterator[str]) -> AsyncIterator[str]:
    yield format_event("delta", {"text": first})
    try:
        async for text in deltas:
            yield format_event("delta", {"text": text})
    except APIError:
        yield format_event("error", {"code": "llm_unavailable"})
        return
    yield format_event("done", {})


async def stream_reply(db: AsyncSession, request: ChatRequest) -> AsyncIterator[str]:
    if request.messages[-1].role != "user":
        raise ChatError("invalid_messages")
    if any(
        turn.role == "user" and len(turn.content) > MAX_MESSAGE_CHARS for turn in request.messages
    ):
        raise ChatError("message_too_long")

    lesson = None
    if request.lesson_slug is not None:
        lesson = await lesson_service.get_lesson(db, request.lesson_slug)
        if lesson is None:
            raise ChatError("unknown_lesson")

    deltas = llm.stream_chat(build_messages(request, lesson))
    # Awaiting the first token turns "LLM is down" into an HTTP error instead of a broken stream.
    try:
        first = await anext(deltas, "")
    except APIError as error:
        raise ChatError("llm_unavailable") from error
    # stream_chat never yields empty text, so "" means the model produced nothing visible.
    if not first:
        raise ChatError("empty_reply")
    return _relay(first, deltas)

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from openai import APIError, NotFoundError
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.schemas.chat import (
    ChatAction,
    ChatLogEntry,
    ChatRequest,
    ChatSource,
    ChatSourcesEvent,
    ToolCall,
)
from app.schemas.lesson import LessonDetail, Model3DOut
from app.schemas.rag import RetrievedChunk
from app.services import chat_logs, llm, rag
from app.services import lessons as lesson_service
from app.services.prompts import build_system_prompt
from app.services.tools import build_tools, describe_result, validate_call

MAX_MESSAGE_CHARS = 1000
MAX_HISTORY_MESSAGES = 12
RETRIEVAL_TURNS = 2


class ChatError(Exception):
    def __init__(self, code: str, **context: str) -> None:
        super().__init__(code)
        self.code = code
        self.context = context

    def to_detail(self) -> dict[str, str]:
        return {"code": self.code, **self.context}


def llm_failure(error: APIError, model: str) -> ChatError:
    if isinstance(error, NotFoundError):
        return ChatError("model_missing", model=model)
    return ChatError("llm_unavailable")


def format_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _event(event: str, payload: BaseModel) -> str:
    return format_event(event, payload.model_dump(mode="json"))


def build_retrieval_query(request: ChatRequest) -> str:
    questions = [turn.content for turn in request.messages if turn.role == "user"]
    return "\n".join(questions[-RETRIEVAL_TURNS:])


def find_model(lesson: LessonDetail | None, model_key: str | None) -> Model3DOut | None:
    if lesson is None:
        return None
    return next((item for item in lesson.models if item.key == model_key), None)


def build_messages(
    request: ChatRequest,
    lesson: LessonDetail | None,
    chunks: list[RetrievedChunk],
    has_tools: bool = False,
) -> list[dict[str, Any]]:
    model = find_model(lesson, request.model_key)
    system = build_system_prompt(request, lesson, model, chunks, has_tools)
    history = [turn.model_dump() for turn in request.messages[-MAX_HISTORY_MESSAGES:]]
    return [{"role": "system", "content": system}, *history]


def to_sources(chunks: list[RetrievedChunk]) -> list[ChatSource]:
    return [
        ChatSource.model_validate({"number": number, **chunk.model_dump()})
        for number, chunk in enumerate(chunks, start=1)
    ]


def build_follow_up(
    messages: list[dict[str, Any]],
    calls: list[ToolCall],
    results: list[str],
) -> list[dict[str, Any]]:
    assistant = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in calls
        ],
    }
    replies = [
        {"role": "tool", "tool_call_id": call.id, "content": result}
        for call, result in zip(calls, results, strict=True)
    ]
    return [*messages, assistant, *replies]


async def _prepend(
    first: str | ToolCall, rest: AsyncIterator[str | ToolCall]
) -> AsyncIterator[str | ToolCall]:
    yield first
    async for item in rest:
        yield item


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def build_log(
    request: ChatRequest,
    answer: str,
    chunks: list[RetrievedChunk],
    actions: list[ChatAction],
    error_code: str | None,
    first_token_ms: int | None,
    total_ms: int,
) -> ChatLogEntry:
    return ChatLogEntry(
        lesson_slug=request.lesson_slug,
        model_key=request.model_key,
        mode=request.mode,
        language=request.language,
        use_knowledge=request.use_knowledge,
        question=request.messages[-1].content,
        answer=answer,
        sources=[
            {
                "lesson_slug": chunk.lesson_slug,
                "heading": chunk.heading,
                "distance": round(chunk.distance, 4),
            }
            for chunk in chunks
        ],
        actions=[action.model_dump() for action in actions],
        error_code=error_code,
        first_token_ms=first_token_ms,
        total_ms=total_ms,
        llm_model=settings.llm_model,
        embedding_model=settings.embedding_model if request.use_knowledge else None,
        reasoning_effort=settings.llm_reasoning_effort or None,
    )


async def _converse(
    first: str | ToolCall,
    items: AsyncIterator[str | ToolCall],
    messages: list[dict[str, Any]],
    model: Model3DOut | None,
    request: ChatRequest,
    chunks: list[RetrievedChunk],
    started: float,
) -> AsyncIterator[str]:
    sources = to_sources(chunks)
    if sources:
        yield _event("sources", ChatSourcesEvent(sources=sources))
    text = ""
    first_token_ms: int | None = None
    calls: list[ToolCall] = []
    actions: list[ChatAction] = []
    error: dict[str, str] | None = None
    try:
        async for item in _prepend(first, items):
            if isinstance(item, ToolCall):
                calls.append(item)
                continue
            if first_token_ms is None:
                first_token_ms = _elapsed_ms(started)
            text += item
            yield format_event("delta", {"text": item})

        validated = [validate_call(call, model, request.context) for call in calls]
        actions = [action for action in validated if action is not None]
        for action in actions:
            yield _event("action", action)

        if calls and not text:
            results = [describe_result(action, model, request.context) for action in validated]
            async for item in llm.stream_chat(build_follow_up(messages, calls, results)):
                if isinstance(item, str):
                    if first_token_ms is None:
                        first_token_ms = _elapsed_ms(started)
                    text += item
                    yield format_event("delta", {"text": item})
        if not text:
            error = {"code": "empty_reply"}
    except APIError as failure:
        error = llm_failure(failure, settings.llm_model).to_detail()

    await chat_logs.save(
        build_log(
            request,
            text,
            chunks,
            actions,
            error["code"] if error else None,
            first_token_ms,
            _elapsed_ms(started),
        )
    )
    yield format_event("error", error) if error else format_event("done", {})


async def stream_reply(db: AsyncSession, request: ChatRequest) -> AsyncIterator[str]:
    started = time.perf_counter()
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

    chunks: list[RetrievedChunk] = []
    if request.use_knowledge:
        try:
            [query_embedding] = await llm.embed([build_retrieval_query(request)])
        except APIError as error:
            raise llm_failure(error, settings.embedding_model) from error
        chunks = await rag.search(db, query_embedding, lesson)

    model = find_model(lesson, request.model_key)
    tools = build_tools(model, request.context)
    messages = build_messages(request, lesson, chunks, has_tools=bool(tools))
    items = llm.stream_chat(messages, tools)
    try:
        first = await anext(items, None)
    except APIError as error:
        raise llm_failure(error, settings.llm_model) from error
    if first is None:
        raise ChatError("empty_reply")
    return _converse(first, items, messages, model, request, chunks, started)

import json
from collections.abc import AsyncIterator
from typing import Any

from openai import APIError, NotFoundError
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.schemas.chat import ChatAction, ChatRequest, ChatSource, ChatSourcesEvent, ToolCall
from app.schemas.lesson import LessonDetail, Model3DOut
from app.schemas.rag import RetrievedChunk
from app.services import lessons as lesson_service
from app.services import llm, rag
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


async def _converse(
    first: str | ToolCall,
    items: AsyncIterator[str | ToolCall],
    messages: list[dict[str, Any]],
    model: Model3DOut | None,
    request: ChatRequest,
    sources: list[ChatSource],
) -> AsyncIterator[str]:
    if sources:
        yield _event("sources", ChatSourcesEvent(sources=sources))
    text = ""
    calls: list[ToolCall] = []
    try:
        async for item in _prepend(first, items):
            if isinstance(item, ToolCall):
                calls.append(item)
                continue
            text += item
            yield format_event("delta", {"text": item})

        actions: list[ChatAction | None] = [
            validate_call(call, model, request.context) for call in calls
        ]
        for action in actions:
            if action is not None:
                yield _event("action", action)

        if calls and not text:
            results = [describe_result(action, model, request.context) for action in actions]
            async for item in llm.stream_chat(build_follow_up(messages, calls, results)):
                if isinstance(item, str):
                    text += item
                    yield format_event("delta", {"text": item})
    except APIError as error:
        yield format_event("error", llm_failure(error, settings.llm_model).to_detail())
        return
    if not text:
        yield format_event("error", {"code": "empty_reply"})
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
    return _converse(first, items, messages, model, request, to_sources(chunks))

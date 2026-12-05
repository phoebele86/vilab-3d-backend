from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI

from app.core.config import settings
from app.schemas.chat import ToolCall

client = AsyncOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key)

THINK_OPEN, THINK_CLOSE = "<think>", "</think>"


async def drop_leading_thinking(deltas: AsyncIterator[str]) -> AsyncIterator[str]:
    head = ""
    async for delta in deltas:
        head += delta
        text = head.lstrip()
        if THINK_OPEN.startswith(text):
            continue
        if text.startswith(THINK_OPEN):
            end = text.find(THINK_CLOSE)
            if end == -1:
                continue
            text = text[end + len(THINK_CLOSE) :].lstrip()
            head = ""
            if not text:
                continue
        yield text
        break
    async for delta in deltas:
        yield delta


async def embed(texts: list[str]) -> list[list[float]]:
    response = await client.embeddings.create(model=settings.embedding_model, input=texts)
    return [item.embedding for item in response.data]


async def stream_chat(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
) -> AsyncIterator[str | ToolCall]:
    calls: dict[int, dict[str, str]] = {}

    options: dict[str, Any] = {}
    if tools:
        options["tools"] = tools
    if settings.llm_reasoning_effort:
        options["reasoning_effort"] = settings.llm_reasoning_effort

    async def content_deltas() -> AsyncIterator[str]:
        stream = await client.chat.completions.create(
            model=settings.llm_model, messages=messages, stream=True, **options
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            for call in delta.tool_calls or []:
                entry = calls.setdefault(call.index, {"id": "", "name": "", "arguments": ""})
                entry["id"] = entry["id"] or call.id or f"call_{call.index}"
                if call.function is not None:
                    entry["name"] = entry["name"] or call.function.name or ""
                    entry["arguments"] += call.function.arguments or ""
            if delta.content:
                yield delta.content

    async for text in drop_leading_thinking(content_deltas()):
        yield text
    for entry in calls.values():
        yield ToolCall.model_validate(entry)

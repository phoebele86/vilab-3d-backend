from collections.abc import AsyncIterator

from openai import AsyncOpenAI

from app.core.config import settings

# Works with Ollama locally and with any OpenAI-compatible API in production.
client = AsyncOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key)

THINK_OPEN, THINK_CLOSE = "<think>", "</think>"


# Qwen3 may still open with an (often empty) <think> block even under /no_think.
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


async def _content_deltas(messages: list[dict[str, str]]) -> AsyncIterator[str]:
    stream = await client.chat.completions.create(
        model=settings.llm_model,
        messages=messages,
        stream=True,
    )
    async for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content


def stream_chat(messages: list[dict[str, str]]) -> AsyncIterator[str]:
    return drop_leading_thinking(_content_deltas(messages))

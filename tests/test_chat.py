import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError

from app.core.database import get_db
from app.main import app
from app.schemas.chat import ChatRequest
from app.schemas.lesson import LessonDetail
from app.services import lessons as lesson_service
from app.services import llm
from app.services.chat import MAX_HISTORY_MESSAGES, MAX_MESSAGE_CHARS, build_messages

LESSON = LessonDetail.model_validate(
    {
        "slug": "8-biology-33",
        "subject": "biology",
        "grade": 8,
        "chapter_no": 7,
        "chapter_title": {"vi": "Sinh học cơ thể người", "en": "Human biology"},
        "lesson_no": 33,
        "title": {"vi": "Máu và hệ tuần hoàn của cơ thể người", "en": "Blood and circulation"},
        "summary": None,
        "model_count": 1,
        "models": [
            {
                "key": "heart",
                "engine": "model",
                "scenario": None,
                "name": {"vi": "Cấu tạo tim người", "en": "Structure of the human heart"},
                "path": "biology/heart.glb",
                "config": {},
                "structures": [{"node": "left-ventricle", "label": {"vi": "Tâm thất trái"}}],
            }
        ],
    }
)

LLM_DOWN = APIConnectionError(request=httpx.Request("POST", "http://llm.test"))


def fake_llm(*chunks: str, error: Exception | None = None) -> Callable[..., AsyncIterator[str]]:
    async def stream(_messages: list[dict[str, str]]) -> AsyncIterator[str]:
        for chunk in chunks:
            yield chunk
        if error is not None:
            raise error

    return stream


def read_events(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def ask(question: str, **extra: Any) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": question}], **extra}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    async def no_db() -> AsyncIterator[None]:
        yield None

    async def get_lesson(_db: object, slug: str) -> LessonDetail | None:
        return LESSON if slug == LESSON.slug else None

    monkeypatch.setattr(lesson_service, "get_lesson", get_lesson)
    app.dependency_overrides[get_db] = no_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_chat_streams_deltas_then_done(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "stream_chat", fake_llm("Tim có ", "4 ngăn."))

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?", lesson_slug="8-biology-33"))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert read_events(response.text) == [
        ("delta", {"text": "Tim có "}),
        ("delta", {"text": "4 ngăn."}),
        ("done", {}),
    ]


def test_chat_reports_llm_failure_mid_stream(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "stream_chat", fake_llm("Tim ", error=LLM_DOWN))

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert read_events(response.text)[-1] == ("error", {"code": "llm_unavailable"})


def test_chat_returns_503_when_llm_is_down(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "stream_chat", fake_llm(error=LLM_DOWN))

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "llm_unavailable"}}


@pytest.mark.parametrize(
    ("payload", "status", "code"),
    [
        (ask("Tim có mấy ngăn?", lesson_slug="9-physics-999"), 404, "unknown_lesson"),
        (ask("a" * (MAX_MESSAGE_CHARS + 1)), 422, "message_too_long"),
        ({"messages": [{"role": "assistant", "content": "Xin chào"}]}, 422, "invalid_messages"),
    ],
)
def test_chat_rejects_bad_requests_with_stable_codes(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
    status: int,
    code: str,
) -> None:
    monkeypatch.setattr(llm, "stream_chat", fake_llm("unused"))

    response = client.post("/api/v1/chat", json=payload)

    assert response.status_code == status
    assert response.json() == {"detail": {"code": code}}


def test_chat_returns_502_when_the_model_says_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "stream_chat", fake_llm())

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert response.status_code == 502
    assert response.json() == {"detail": {"code": "empty_reply"}}


def test_db_session_closes_before_the_reply_streams(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []

    async def tracked_db() -> AsyncIterator[None]:
        events.append("db-open")
        yield None
        events.append("db-close")

    async def stream(_messages: list[dict[str, str]]) -> AsyncIterator[str]:
        yield "Tim "
        events.append("second-chunk")
        yield "có 4 ngăn."

    app.dependency_overrides[get_db] = tracked_db
    monkeypatch.setattr(llm, "stream_chat", stream)

    client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert events == ["db-open", "db-close", "second-chunk"]


def test_system_prompt_describes_lesson_model_and_mode() -> None:
    request = ChatRequest.model_validate(
        ask("Vì sao thành tâm thất trái dày?", model_key="heart", mode="solution", language="en")
    )

    system = build_messages(request, LESSON)[0]["content"]

    assert "lớp 8, bài 33: Máu và hệ tuần hoàn" in system
    assert "Mô hình 3D đang mở: Cấu tạo tim người." in system
    assert "Tâm thất trái" in system
    assert "Xem lời giải" in system
    assert "tiếng Anh" in system


def test_history_is_trimmed_to_the_latest_messages() -> None:
    turns = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"m{index}"}
        for index in range(MAX_HISTORY_MESSAGES + 5)
    ]
    request = ChatRequest.model_validate({"messages": turns})

    messages = build_messages(request, None)

    assert len(messages) == MAX_HISTORY_MESSAGES + 1
    assert messages[-1]["content"] == turns[-1]["content"]


def collect_visible_text(chunks: list[str]) -> list[str]:
    async def source() -> AsyncIterator[str]:
        for chunk in chunks:
            yield chunk

    async def run() -> list[str]:
        return [text async for text in llm.drop_leading_thinking(source())]

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("chunks", "visible"),
    [
        (["<thi", "nk>\nhmm</th", "ink>\n\n", "Tim có", " 4 ngăn."], ["Tim có", " 4 ngăn."]),
        (["<think>", "</think>", "\n\nTim"], ["Tim"]),
        (["Tim có", " 4 ngăn."], ["Tim có", " 4 ngăn."]),
        (["  ", "<b>x", "y"], ["<b>x", "y"]),
    ],
)
def test_leading_thinking_block_is_hidden(chunks: list[str], visible: list[str]) -> None:
    assert collect_visible_text(chunks) == visible

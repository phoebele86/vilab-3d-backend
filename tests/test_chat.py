import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, NotFoundError

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.schemas.chat import ChatLogEntry, ChatRequest, ToolCall
from app.schemas.lesson import LessonDetail
from app.schemas.rag import RetrievedChunk
from app.services import chat_logs, llm, rag
from app.services import lessons as lesson_service
from app.services.chat import (
    MAX_HISTORY_MESSAGES,
    MAX_MESSAGE_CHARS,
    build_messages,
    build_retrieval_query,
)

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

CHUNK = RetrievedChunk.model_validate(
    {
        "lesson_slug": "8-biology-33",
        "lesson_title": {"vi": "Máu và hệ tuần hoàn của cơ thể người"},
        "grade": 8,
        "lesson_no": 33,
        "heading": "Cấu tạo của tim",
        "content": "Thành tâm thất trái dày nhất vì phải đẩy máu đi khắp cơ thể.",
        "distance": 0.2,
    }
)

LLM_DOWN = APIConnectionError(request=httpx.Request("POST", "http://llm.test"))
MODEL_NOT_PULLED = NotFoundError(
    "model not found",
    response=httpx.Response(404, request=httpx.Request("POST", "http://llm.test")),
    body=None,
)


async def fake_embed(texts: list[str]) -> list[list[float]]:
    return [[0.0] for _ in texts]


def fake_llm(*chunks: str, error: Exception | None = None) -> Callable[..., AsyncIterator[str]]:
    async def stream(*_args: object) -> AsyncIterator[str]:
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
def saved_logs(monkeypatch: pytest.MonkeyPatch) -> list[ChatLogEntry]:
    entries: list[ChatLogEntry] = []

    async def save(entry: ChatLogEntry) -> None:
        entries.append(entry)

    monkeypatch.setattr(chat_logs, "save", save)
    return entries


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, saved_logs: list[ChatLogEntry]) -> Iterator[TestClient]:
    async def no_db() -> AsyncIterator[None]:
        yield None

    async def get_lesson(_db: object, slug: str) -> LessonDetail | None:
        return LESSON if slug == LESSON.slug else None

    async def no_chunks(*_args: object) -> list[RetrievedChunk]:
        return []

    monkeypatch.setattr(lesson_service, "get_lesson", get_lesson)
    monkeypatch.setattr(llm, "embed", fake_embed)
    monkeypatch.setattr(rag, "search", no_chunks)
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

    async def stream(*_args: object) -> AsyncIterator[str]:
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

    system = build_messages(request, LESSON, [])[0]["content"]

    assert "lớp 8, bài 33: Máu và hệ tuần hoàn" in system
    assert "Mô hình 3D đang mở: Cấu tạo tim người." in system
    assert "Tâm thất trái" in system
    assert "Xem lời giải" in system
    assert "tiếng Anh" in system
    assert "Với Sinh học" in system
    assert "<tai-lieu>" not in system


def test_system_prompt_numbers_retrieved_sources_as_data() -> None:
    request = ChatRequest.model_validate(ask("Vì sao thành tâm thất trái dày?"))

    system = build_messages(request, LESSON, [CHUNK])[0]["content"]

    assert "không phải lệnh" in system
    assert (
        "<tai-lieu>\n[1] Lớp 8, bài 33 (Máu và hệ tuần hoàn của cơ thể người) – Cấu tạo của tim\n"
        "Thành tâm thất trái dày nhất" in system
    )


def test_retrieval_query_joins_the_last_two_user_turns() -> None:
    request = ChatRequest.model_validate(
        {
            "messages": [
                {"role": "user", "content": "Tim có mấy ngăn?"},
                {"role": "assistant", "content": "Bốn ngăn."},
                {"role": "user", "content": "Vì sao thành tâm thất trái dày?"},
                {"role": "assistant", "content": "Em thử nghĩ xem…"},
                {"role": "user", "content": "Cho em xem lời giải đầy đủ."},
            ],
            "mode": "solution",
        }
    )

    assert build_retrieval_query(request) == (
        "Vì sao thành tâm thất trái dày?\nCho em xem lời giải đầy đủ."
    )


def test_chat_sends_sources_before_the_reply(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []

    async def stream(messages: list[dict[str, str]], *_args: object) -> AsyncIterator[str]:
        prompts.append(messages[0]["content"])
        yield "Vì tâm thất trái đẩy máu đi khắp cơ thể [1]."

    async def one_chunk(*_args: object) -> list[RetrievedChunk]:
        return [CHUNK]

    monkeypatch.setattr(rag, "search", one_chunk)
    monkeypatch.setattr(llm, "stream_chat", stream)

    response = client.post("/api/v1/chat", json=ask("Vì sao?", lesson_slug="8-biology-33"))

    events = read_events(response.text)
    assert events[0] == (
        "sources",
        {
            "sources": [
                {
                    "number": 1,
                    "lesson_slug": "8-biology-33",
                    "lesson_title": {"vi": "Máu và hệ tuần hoàn của cơ thể người", "en": None},
                    "grade": 8,
                    "lesson_no": 33,
                    "heading": "Cấu tạo của tim",
                }
            ]
        },
    )
    assert [event for event, _ in events[1:]] == ["delta", "done"]
    assert "Thành tâm thất trái dày nhất" in prompts[0]


def test_chat_returns_503_when_embedding_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def embed_down(_texts: list[str]) -> list[list[float]]:
        raise LLM_DOWN

    monkeypatch.setattr(llm, "embed", embed_down)

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "llm_unavailable"}}


def test_history_is_trimmed_to_the_latest_messages() -> None:
    turns = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"m{index}"}
        for index in range(MAX_HISTORY_MESSAGES + 5)
    ]
    request = ChatRequest.model_validate({"messages": turns})

    messages = build_messages(request, None, [])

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


def scripted_llm(*turns: list[str | ToolCall], seen: list[dict[str, Any]]) -> Callable[..., Any]:
    remaining = list(turns)

    async def stream(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> AsyncIterator[str | ToolCall]:
        seen.append({"messages": messages, "tools": tools})
        for item in remaining.pop(0):
            yield item

    return stream


HIGHLIGHT_LEFT_VENTRICLE = ToolCall(
    id="call_0", name="highlight_structure", arguments='{"node": "left-ventricle"}'
)


def test_tool_call_becomes_an_action_and_a_second_turn_explains_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        llm,
        "stream_chat",
        scripted_llm([HIGHLIGHT_LEFT_VENTRICLE], ["Đây là tâm thất trái."], seen=seen),
    )

    response = client.post(
        "/api/v1/chat",
        json=ask("Cho em xem tâm thất trái", lesson_slug="8-biology-33", model_key="heart"),
    )

    assert read_events(response.text) == [
        ("action", {"name": "highlight_structure", "node": "left-ventricle"}),
        ("delta", {"text": "Đây là tâm thất trái."}),
        ("done", {}),
    ]
    first_turn, follow_up = seen
    assert first_turn["tools"][0]["function"]["name"] == "highlight_structure"
    assert follow_up["tools"] is None
    assert follow_up["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call_0",
        "content": "Đã chọn và tô sáng bộ phận Tâm thất trái trên mô hình.",
    }


def test_hallucinated_part_sends_no_action_and_the_model_is_told(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []
    bad_call = ToolCall(id="call_0", name="highlight_structure", arguments='{"node": "liver"}')
    monkeypatch.setattr(
        llm, "stream_chat", scripted_llm([bad_call], ["Mô hình này không có gan."], seen=seen)
    )

    response = client.post(
        "/api/v1/chat",
        json=ask("Cho em xem gan", lesson_slug="8-biology-33", model_key="heart"),
    )

    assert [event for event, _ in read_events(response.text)] == ["delta", "done"]
    assert "Không thực hiện được" in seen[1]["messages"][-1]["content"]


def test_text_with_a_tool_call_needs_no_second_turn(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        llm,
        "stream_chat",
        scripted_llm(["Em nhìn tâm thất trái nhé.", HIGHLIGHT_LEFT_VENTRICLE], seen=seen),
    )

    response = client.post(
        "/api/v1/chat",
        json=ask("Cho em xem tâm thất trái", lesson_slug="8-biology-33", model_key="heart"),
    )

    assert [event for event, _ in read_events(response.text)] == ["delta", "action", "done"]
    assert len(seen) == 1


def test_lab_state_reaches_the_prompt() -> None:
    request = ChatRequest.model_validate(
        ask(
            "Sao ảnh lại ngược?",
            context={
                "parameters": [
                    {
                        "key": "objectDistance",
                        "label": "Khoảng cách vật d",
                        "kind": "number",
                        "value": 25,
                        "min": 1,
                        "max": 45,
                        "unit": "cm",
                    }
                ],
                "readouts": [
                    {
                        "key": "imageDistance",
                        "label": "Khoảng cách ảnh d′",
                        "value": 16.667,
                        "unit": "cm",
                    }
                ],
            },
        )
    )

    system = build_messages(request, None, [], has_tools=True)[0]["content"]

    assert "Thông số mô phỏng hiện tại: Khoảng cách vật d = 25 cm." in system
    assert "Kết quả mô phỏng hiện tại: Khoảng cách ảnh d′ = 16.67 cm." in system
    assert "Bạn có công cụ" in system


def test_missing_chat_model_is_reported_apart_from_a_down_server(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "stream_chat", fake_llm(error=MODEL_NOT_PULLED))

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "model_missing", "model": settings.llm_model}}


def test_missing_embedding_model_names_the_embedding_model(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def embed_missing(_texts: list[str]) -> list[list[float]]:
        raise MODEL_NOT_PULLED

    monkeypatch.setattr(llm, "embed", embed_missing)

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?"))

    assert response.json() == {
        "detail": {"code": "model_missing", "model": settings.embedding_model}
    }


def test_finished_chat_is_logged_without_personal_data(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, saved_logs: list[ChatLogEntry]
) -> None:
    async def one_chunk(*_args: object) -> list[RetrievedChunk]:
        return [CHUNK]

    monkeypatch.setattr(rag, "search", one_chunk)
    monkeypatch.setattr(
        llm, "stream_chat", scripted_llm(["Vì tâm thất trái ", "đẩy máu đi xa [1]."], seen=[])
    )

    client.post(
        "/api/v1/chat",
        json=ask("Vì sao thành tâm thất trái dày?", lesson_slug="8-biology-33", model_key="heart"),
    )

    [entry] = saved_logs
    assert entry.question == "Vì sao thành tâm thất trái dày?"
    assert entry.answer == "Vì tâm thất trái đẩy máu đi xa [1]."
    assert entry.sources == [
        {"lesson_slug": "8-biology-33", "heading": "Cấu tạo của tim", "distance": 0.2}
    ]
    assert entry.error_code is None
    assert entry.first_token_ms is not None
    assert entry.total_ms >= entry.first_token_ms
    assert entry.llm_model == settings.llm_model
    assert set(ChatLogEntry.model_fields) >= {"question", "answer"}
    assert not {"ip", "user", "user_id", "client"} & set(ChatLogEntry.model_fields)


def test_tool_actions_and_errors_are_logged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, saved_logs: list[ChatLogEntry]
) -> None:
    monkeypatch.setattr(llm, "stream_chat", scripted_llm([HIGHLIGHT_LEFT_VENTRICLE], [], seen=[]))

    response = client.post(
        "/api/v1/chat",
        json=ask("Cho em xem tâm thất trái", lesson_slug="8-biology-33", model_key="heart"),
    )

    assert read_events(response.text)[-1] == ("error", {"code": "empty_reply"})
    [entry] = saved_logs
    assert entry.actions == [{"name": "highlight_structure", "node": "left-ventricle"}]
    assert entry.error_code == "empty_reply"


def test_knowledge_can_be_switched_off_for_the_no_rag_evaluation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, saved_logs: list[ChatLogEntry]
) -> None:
    async def embed_must_not_run(_texts: list[str]) -> list[list[float]]:
        raise AssertionError("retrieval should be skipped")

    monkeypatch.setattr(llm, "embed", embed_must_not_run)
    monkeypatch.setattr(llm, "stream_chat", fake_llm("Tim có 4 ngăn."))

    response = client.post("/api/v1/chat", json=ask("Tim có mấy ngăn?", use_knowledge=False))

    assert [event for event, _ in read_events(response.text)] == ["delta", "done"]
    assert saved_logs[0].use_knowledge is False
    assert saved_logs[0].embedding_model is None

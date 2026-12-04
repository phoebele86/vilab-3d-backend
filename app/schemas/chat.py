from typing import Literal

from pydantic import BaseModel, Field

ChatRole = Literal["user", "assistant"]
# "guide" hints step by step; "solution" is sent when the student presses "show solution".
ChatMode = Literal["guide", "solution"]
ChatLanguage = Literal["vi", "en"]


class ChatTurn(BaseModel):
    role: ChatRole
    content: str = Field(min_length=1)


class ChatRequest(BaseModel):
    messages: list[ChatTurn] = Field(min_length=1)
    lesson_slug: str | None = None
    model_key: str | None = None
    mode: ChatMode = "guide"
    language: ChatLanguage = "vi"

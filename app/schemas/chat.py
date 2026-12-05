from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.common import LocalizedText

ChatRole = Literal["user", "assistant"]
ChatMode = Literal["guide", "solution"]
ChatLanguage = Literal["vi", "en"]
ParameterKind = Literal["number", "choice", "toggle"]
ParameterValue = float | str | bool


class ChatTurn(BaseModel):
    role: ChatRole
    content: str = Field(min_length=1)


class LabParameter(BaseModel):
    key: str
    label: str
    kind: ParameterKind
    value: ParameterValue
    min: float | None = None
    max: float | None = None
    unit: str | None = None
    options: list[str] | None = None


class LabReadout(BaseModel):
    key: str
    label: str
    value: float | None
    unit: str | None = None


class LabContext(BaseModel):
    selected_structure: str | None = None
    parameters: list[LabParameter] = []
    readouts: list[LabReadout] = []


class ChatRequest(BaseModel):
    messages: list[ChatTurn] = Field(min_length=1)
    lesson_slug: str | None = None
    model_key: str | None = None
    mode: ChatMode = "guide"
    language: ChatLanguage = "vi"
    context: LabContext | None = None
    use_knowledge: bool = True


class ChatSource(BaseModel):
    number: int
    lesson_slug: str
    lesson_title: LocalizedText
    grade: int
    lesson_no: int
    heading: str


class ChatSourcesEvent(BaseModel):
    sources: list[ChatSource]


class HighlightStructureAction(BaseModel):
    name: Literal["highlight_structure"] = "highlight_structure"
    node: str


class SetParametersAction(BaseModel):
    name: Literal["set_parameters"] = "set_parameters"
    values: dict[str, ParameterValue]


ChatAction = Annotated[HighlightStructureAction | SetParametersAction, Field(discriminator="name")]


class ChatStreamPayloads(BaseModel):
    sources: ChatSourcesEvent
    action: ChatAction


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: str


class ChatLogEntry(BaseModel):
    lesson_slug: str | None
    model_key: str | None
    mode: ChatMode
    language: ChatLanguage
    use_knowledge: bool
    question: str
    answer: str
    sources: list[dict[str, object]]
    actions: list[dict[str, object]]
    error_code: str | None
    first_token_ms: int | None
    total_ms: int
    llm_model: str
    embedding_model: str | None
    reasoning_effort: str | None

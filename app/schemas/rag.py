from pydantic import BaseModel

from app.schemas.common import LocalizedText


class RetrievedChunk(BaseModel):
    lesson_slug: str
    lesson_title: LocalizedText
    grade: int
    lesson_no: int
    heading: str
    content: str
    distance: float

from pydantic import BaseModel


class LocalizedText(BaseModel):
    vi: str
    en: str | None = None

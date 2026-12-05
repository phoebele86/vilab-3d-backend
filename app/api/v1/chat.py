from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.chat import ChatRequest, ChatStreamPayloads
from app.services import chat as chat_service

router = APIRouter(prefix="/chat", tags=["chat"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

ShortDbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]


STREAM_DOCS = {
    200: {
        "model": ChatStreamPayloads,
        "description": "SSE stream. Events: `sources` (ChatSourcesEvent, optional, first), "
        '`delta` {"text"}, `action` (ChatAction, after the text), then `done` {} or '
        '`error` {"code"}.',
    }
}


@router.post("", response_class=StreamingResponse, responses=STREAM_DOCS)
async def chat(request: ChatRequest, db: ShortDbSession) -> StreamingResponse:
    events = await chat_service.stream_reply(db, request)
    return StreamingResponse(events, media_type="text/event-stream", headers=SSE_HEADERS)

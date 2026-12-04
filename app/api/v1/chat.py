from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.chat import ChatRequest
from app.services import chat as chat_service

router = APIRouter(prefix="/chat", tags=["chat"])

# Stops proxies from buffering the stream so tokens reach the browser as they are generated.
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

# The session is only needed to look up the lesson; the default scope would hold a pooled
# connection open for the whole (often 30 s+) reply stream.
ShortDbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]


@router.post("", response_class=StreamingResponse)
async def chat(request: ChatRequest, db: ShortDbSession) -> StreamingResponse:
    events = await chat_service.stream_reply(db, request)
    return StreamingResponse(events, media_type="text/event-stream", headers=SSE_HEADERS)

import logging

from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.models import ChatLog
from app.schemas.chat import ChatLogEntry

logger = logging.getLogger(__name__)


async def save(entry: ChatLogEntry) -> None:
    try:
        async with SessionLocal() as session:
            session.add(ChatLog(**entry.model_dump()))
            await session.commit()
    except SQLAlchemyError:
        logger.exception("Could not save chat log")

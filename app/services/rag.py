from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ContentChunk, Lesson
from app.schemas.lesson import LessonDetail
from app.schemas.rag import RetrievedChunk

TOP_K = 4
MAX_DISTANCE = 0.5
SAME_LESSON_BONUS = 0.05


async def search(
    db: AsyncSession, embedding: list[float], lesson: LessonDetail | None
) -> list[RetrievedChunk]:
    distance = ContentChunk.embedding.cosine_distance(embedding)
    query = (
        select(ContentChunk, Lesson, distance.label("distance"))
        .join(Lesson, ContentChunk.lesson_id == Lesson.id)
        .where(distance <= MAX_DISTANCE)
        .limit(TOP_K)
    )
    if lesson is None:
        query = query.order_by(distance)
    else:
        bonus = case((Lesson.slug == lesson.slug, SAME_LESSON_BONUS), else_=0.0)
        query = query.where(
            ContentChunk.subject == lesson.subject, ContentChunk.grade <= lesson.grade
        ).order_by(distance - bonus)

    rows = await db.execute(query)
    return [
        RetrievedChunk.model_validate(
            {
                "lesson_slug": chunk_lesson.slug,
                "lesson_title": chunk_lesson.title,
                "grade": chunk_lesson.grade,
                "lesson_no": chunk_lesson.lesson_no,
                "heading": chunk.heading,
                "content": chunk.content,
                "distance": chunk_distance,
            }
        )
        for chunk, chunk_lesson, chunk_distance in rows.all()
    ]

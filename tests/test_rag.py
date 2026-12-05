import asyncio
import math

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import settings
from app.models import ContentChunk, Lesson
from app.schemas.lesson import LessonDetail
from app.services import rag

DIM = settings.embedding_dim


def unit_vector(cosine_to_axis: float) -> list[float]:
    vector = [0.0] * DIM
    vector[0] = cosine_to_axis
    vector[1] = math.sqrt(1 - cosine_to_axis**2)
    return vector


QUERY = unit_vector(1.0)

LESSONS = {
    "current": ("8-biology-901", "biology", 8, 901),
    "earlier_grade": ("7-biology-902", "biology", 7, 902),
    "later_grade": ("9-biology-903", "biology", 9, 903),
    "other_subject": ("8-physics-904", "physics", 8, 904),
}


async def run_search(lesson_key: str | None) -> list[str]:
    engine = create_async_engine(settings.database_url)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, join_transaction_mode="create_savepoint")
        try:
            lessons = {
                key: Lesson(
                    slug=slug, subject=subject, grade=grade, lesson_no=number, title={"vi": slug}
                )
                for key, (slug, subject, grade, number) in LESSONS.items()
            }
            session.add_all(lessons.values())
            await session.flush()

            chunks = [
                ("earlier_grade", "exact match, earlier grade", 1.0),
                ("current", "near match, current lesson", 0.98),
                ("current", "unrelated", 0.0),
                ("later_grade", "exact match, later grade", 1.0),
                ("other_subject", "exact match, other subject", 1.0),
            ]
            session.add_all(
                ContentChunk(
                    lesson_id=lessons[key].id,
                    subject=lessons[key].subject,
                    grade=lessons[key].grade,
                    source=f"test/{index}.md",
                    position=0,
                    heading=heading,
                    content=heading,
                    embedding=unit_vector(cosine),
                )
                for index, (key, heading, cosine) in enumerate(chunks)
            )
            await session.flush()

            current = None
            if lesson_key is not None:
                slug, subject, grade, number = LESSONS[lesson_key]
                current = LessonDetail.model_validate(
                    {
                        "slug": slug,
                        "subject": subject,
                        "grade": grade,
                        "chapter_no": None,
                        "chapter_title": None,
                        "lesson_no": number,
                        "title": {"vi": slug},
                        "summary": None,
                        "model_count": 0,
                        "models": [],
                    }
                )
            results = await rag.search(session, QUERY, current)
            return [chunk.heading for chunk in results]
        finally:
            await session.close()
            await transaction.rollback()
            await engine.dispose()


def test_search_stays_in_subject_and_grade_and_prefers_the_current_lesson() -> None:
    headings = asyncio.run(run_search("current"))

    assert headings == ["near match, current lesson", "exact match, earlier grade"]


def test_search_without_a_lesson_ranks_purely_by_distance() -> None:
    headings = asyncio.run(run_search(None))

    assert headings[-1] == "near match, current lesson"
    assert "unrelated" not in headings
    assert len(headings) == rag.TOP_K

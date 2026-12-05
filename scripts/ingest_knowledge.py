import asyncio
import re
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, insert, select

from app.core.database import SessionLocal, engine
from app.models import ContentChunk, Lesson
from app.services import llm

KNOWLEDGE_DIR = Path(__file__).resolve().parents[1] / "data" / "knowledge"
MAX_CHUNK_CHARS = 1200

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)


def parse_document(text: str) -> tuple[dict[str, Any], str]:
    match = FRONT_MATTER.match(text)
    if match is None:
        raise ValueError("Knowledge file must start with YAML front matter between --- lines")
    return yaml.safe_load(match[1]), match[2]


def split_sections(body: str) -> list[tuple[str, str]]:
    blocks = re.split(r"^## ", body, flags=re.MULTILINE)[1:]
    sections = [
        (heading.strip(), rest.strip()) for heading, _, rest in (b.partition("\n") for b in blocks)
    ]
    return [(heading, content) for heading, content in sections if content]


def split_long(content: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    pieces: list[str] = []
    for paragraph in content.split("\n\n"):
        if pieces and len(pieces[-1]) + len(paragraph) + 2 <= limit:
            pieces[-1] = f"{pieces[-1]}\n\n{paragraph}"
        else:
            pieces.append(paragraph)
    return pieces


def build_chunks(body: str) -> list[tuple[str, str]]:
    return [
        (heading, piece)
        for heading, content in split_sections(body)
        for piece in split_long(content)
    ]


async def ingest_knowledge() -> tuple[int, int]:
    paths = sorted(KNOWLEDGE_DIR.glob("*.md"))
    documents = [(path, *parse_document(path.read_text(encoding="utf-8"))) for path in paths]

    async with SessionLocal() as session:
        slugs = {meta["lesson"] for _, meta, _ in documents}
        lessons = {
            lesson.slug: lesson
            for lesson in await session.scalars(select(Lesson).where(Lesson.slug.in_(slugs)))
        }
        if missing := slugs - lessons.keys():
            raise SystemExit(
                f"Unknown lessons {sorted(missing)}; run scripts.seed_curriculum first"
            )

        rows = []
        for path, meta, body in documents:
            lesson = lessons[meta["lesson"]]
            chunks = build_chunks(body)
            embeddings = await llm.embed(
                [f"{lesson.title['vi']}. {heading}\n{content}" for heading, content in chunks]
            )
            rows += [
                {
                    "lesson_id": lesson.id,
                    "subject": lesson.subject,
                    "grade": lesson.grade,
                    "source": f"knowledge/{path.name}",
                    "position": position,
                    "heading": heading,
                    "content": content,
                    "embedding": embedding,
                }
                for position, ((heading, content), embedding) in enumerate(
                    zip(chunks, embeddings, strict=True)
                )
            ]

        await session.execute(delete(ContentChunk))
        if rows:
            await session.execute(insert(ContentChunk), rows)
        await session.commit()
    await engine.dispose()
    return len(documents), len(rows)


if __name__ == "__main__":
    document_count, chunk_count = asyncio.run(ingest_knowledge())
    print(f"Ingested {document_count} documents into {chunk_count} chunks")

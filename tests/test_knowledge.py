from pathlib import Path

import pytest

from scripts.ingest_knowledge import (
    KNOWLEDGE_DIR,
    MAX_CHUNK_CHARS,
    build_chunks,
    parse_document,
    split_long,
    split_sections,
)
from scripts.seed_curriculum import CURRICULUM_DIR, load_grade

KNOWLEDGE_FILES = sorted(KNOWLEDGE_DIR.glob("*.md"))
LESSON_SLUGS = {
    lesson["slug"] for path in CURRICULUM_DIR.glob("grade-*.yaml") for lesson in load_grade(path)
}


def test_parse_document_reads_front_matter_and_body() -> None:
    meta, body = parse_document(
        "---\nlesson: 8-biology-33\nreviewed: false\n---\n\n## Tim\nBốn ngăn.\n"
    )

    assert meta == {"lesson": "8-biology-33", "reviewed": False}
    assert body.strip() == "## Tim\nBốn ngăn."


def test_parse_document_requires_front_matter() -> None:
    with pytest.raises(ValueError):
        parse_document("## Tim\nBốn ngăn.\n")


def test_split_sections_skips_text_before_the_first_heading_and_empty_sections() -> None:
    body = "Lời dẫn.\n\n## Tim\nBốn ngăn.\n\n## Trống\n\n## Mạch máu\nĐộng mạch, tĩnh mạch.\n"

    assert split_sections(body) == [("Tim", "Bốn ngăn."), ("Mạch máu", "Động mạch, tĩnh mạch.")]


def test_split_long_keeps_paragraphs_whole_and_under_the_limit() -> None:
    paragraphs = ["a" * 40, "b" * 40, "c" * 40]

    pieces = split_long("\n\n".join(paragraphs), limit=90)

    assert pieces == [f"{'a' * 40}\n\n{'b' * 40}", "c" * 40]


@pytest.mark.parametrize("path", KNOWLEDGE_FILES, ids=lambda path: Path(path).stem)
def test_knowledge_file_targets_a_real_lesson_and_chunks_cleanly(path: Path) -> None:
    meta, body = parse_document(path.read_text(encoding="utf-8"))
    chunks = build_chunks(body)

    assert meta["lesson"] in LESSON_SLUGS
    assert path.stem == meta["lesson"]
    assert len(chunks) >= 3
    assert all(heading and content for heading, content in chunks)
    assert all(len(content) <= MAX_CHUNK_CHARS for _, content in chunks)


def test_pilot_lessons_all_have_knowledge() -> None:
    pilot = {"7-chemistry-5", "8-chemistry-2", "8-chemistry-5", "8-biology-33", "8-biology-34"}
    assert pilot | {"9-physics-8"} <= {path.stem for path in KNOWLEDGE_FILES}

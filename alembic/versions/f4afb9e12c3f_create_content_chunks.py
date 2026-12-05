"""create content chunks

Revision ID: f4afb9e12c3f
Revises: 1f6e3cb76787
Create Date: 2026-12-04 10:11:27.675941

"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from alembic import op

revision: str = "f4afb9e12c3f"
down_revision: str | Sequence[str] | None = "1f6e3cb76787"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBEDDING_DIM = 1024


def upgrade() -> None:
    op.create_table(
        "content_chunks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lesson_id", sa.Integer(), nullable=False),
        sa.Column("subject", sa.String(length=16), nullable=False),
        sa.Column("grade", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=255), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=255), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.ForeignKeyConstraint(
            ["lesson_id"],
            ["lessons.id"],
            name=op.f("fk_content_chunks_lesson_id_lessons"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_chunks")),
        sa.UniqueConstraint("source", "position", name=op.f("uq_content_chunks_source_position")),
    )
    op.create_index(
        op.f("ix_content_chunks_lesson_id"), "content_chunks", ["lesson_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_content_chunks_lesson_id"), table_name="content_chunks")
    op.drop_table("content_chunks")

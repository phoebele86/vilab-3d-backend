"""create chat logs

Revision ID: 4e437597a215
Revises: f4afb9e12c3f
Create Date: 2026-12-05 23:35:07.026346

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "4e437597a215"
down_revision: str | Sequence[str] | None = "f4afb9e12c3f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("lesson_slug", sa.String(length=64), nullable=True),
        sa.Column("model_key", sa.String(length=64), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("use_knowledge", sa.Boolean(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error_code", sa.String(length=32), nullable=True),
        sa.Column("first_token_ms", sa.Integer(), nullable=True),
        sa.Column("total_ms", sa.Integer(), nullable=False),
        sa.Column("llm_model", sa.String(length=64), nullable=False),
        sa.Column("embedding_model", sa.String(length=64), nullable=True),
        sa.Column("reasoning_effort", sa.String(length=16), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_logs")),
    )
    op.create_index(op.f("ix_chat_logs_created_at"), "chat_logs", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_chat_logs_created_at"), table_name="chat_logs")
    op.drop_table("chat_logs")

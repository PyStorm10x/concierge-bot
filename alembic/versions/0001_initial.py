"""initial schema: query_log, document_meta

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "query_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("fallback", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "from_cache", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("sources", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_query_log_user_id", "query_log", ["user_id"])
    op.create_index("ix_query_log_fallback", "query_log", ["fallback"])
    op.create_index("ix_query_log_created_at", "query_log", ["created_at"])

    op.create_table(
        "document_meta",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source", sa.String(length=1024), nullable=False),
        sa.Column("doc_type", sa.String(length=32), nullable=False),
        sa.Column("chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_document_meta_source", "document_meta", ["source"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_document_meta_source", table_name="document_meta")
    op.drop_table("document_meta")
    op.drop_index("ix_query_log_created_at", table_name="query_log")
    op.drop_index("ix_query_log_fallback", table_name="query_log")
    op.drop_index("ix_query_log_user_id", table_name="query_log")
    op.drop_table("query_log")

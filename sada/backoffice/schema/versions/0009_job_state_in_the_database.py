"""post-live processing and subtitle translation state in the database

The state of each session's post-live processing used to live in a `traitement.json` file next to the run, and
that of the subtitle translation in a `translation_job.json` next to the transcript. Both are tables now, with
the same status vocabulary as every other job. The processing files still on disk are read once, then renamed
(`traitement.json.imported`); a translation state file is only informative (the translation caches say what is
complete), so it is simply no longer read.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-12 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "processing",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mosque_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("session_index", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            sa.CheckConstraint("status IN ('attente', 'en_cours', 'termine', 'echec')"),
            server_default=sa.text("'attente'"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.Column("step", sa.Text(), nullable=True),
        sa.Column("step_at", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["mosque_id"], ["mosques.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mosque_id", "run_id", "session_index"),
    )

    op.create_table(
        "translation_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mosque_id", sa.Integer(), nullable=False),
        sa.Column("khutba_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            sa.CheckConstraint("status IN ('', 'en_cours', 'pret', 'echec')"),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column("progress", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("started_at", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("finished_at", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["khutba_id"], ["khutbas.id"]),
        sa.ForeignKeyConstraint(["mosque_id"], ["mosques.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("khutba_id"),
    )


def downgrade() -> None:
    op.drop_table("translation_jobs")
    op.drop_table("processing")

"""live captions of the khutba: per-mosque settings

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mosques", sa.Column("captions_screens", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.add_column("mosques", sa.Column("captions_engine", sa.Text(), server_default=sa.text("'local'"), nullable=False))
    op.add_column(
        "mosques", sa.Column("captions_remote_translation", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("mosques", "captions_remote_translation")
    op.drop_column("mosques", "captions_engine")
    op.drop_column("mosques", "captions_screens")

"""studio recitation translation setting

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-10 15:13:56.101181
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mosques",
        sa.Column("recitation_translation", sa.Text(), server_default=sa.text("'ar_fr'"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("mosques", "recitation_translation")

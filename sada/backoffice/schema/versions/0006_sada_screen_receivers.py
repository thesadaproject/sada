"""Sada Screen receivers and their pairings

Two new tables, apart from the studio's `devices` / `device_pairings`: a screen is a read-only receiver and must
never be found where a studio device is looked up. A screen pairing also keeps the mosque the receiver was told
about (`mosque_hint`, found on its network) and its short code in clear while pending, so a Sada Studio of that
mosque on the same network can show and approve it; `rejected` is the studio's refusal.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-09 12:54:38.404142
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "screen_devices",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mosque_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("secret_hash", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("last_seen_at", sa.Float(), nullable=True),
        sa.Column("last_ip", sa.Text(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("audio", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "idle",
            sa.Text(),
            sa.CheckConstraint("idle IN ('prayer_times', 'black')"),
            server_default=sa.text("'prayer_times'"),
            nullable=False,
        ),
        sa.Column("rev", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("whep_sessions", sa.Text(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("watched_at", sa.Float(), nullable=True),
        sa.Column("revoked_at", sa.Text(), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["mosque_id"], ["mosques.id"]),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "screen_pairings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_code_hash", sa.Text(), nullable=False),
        sa.Column("user_code_hash", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            sa.CheckConstraint("status IN ('pending', 'approved', 'claimed', 'rejected')"),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("ip", sa.Text(), nullable=True),
        sa.Column("mosque_id", sa.Integer(), nullable=True),
        sa.Column("device_id", sa.Integer(), nullable=True),
        sa.Column("approved_by", sa.Integer(), nullable=True),
        sa.Column("approved_at", sa.Float(), nullable=True),
        sa.Column("claimed_at", sa.Float(), nullable=True),
        sa.Column("suggested_name", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("mosque_hint", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("user_code", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["device_id"], ["screen_devices.id"]),
        sa.ForeignKeyConstraint(["mosque_id"], ["mosques.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("device_code_hash"),
    )


def downgrade() -> None:
    op.drop_table("screen_pairings")
    op.drop_table("screen_devices")

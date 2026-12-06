"""session number of the programme as an integer

The programme keeps each entry as JSON (`events.data`): a session number saved as text (« 3 ») becomes the whole
number 3, anything that is not a whole number of at least 1 is dropped (the field is optional). No column changes:
this is a data migration, written with SQLAlchemy Core so that it runs the same on SQLite and PostgreSQL.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-06 12:00:00.000000
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WHOLE = re.compile(r"^\s*\+?(\d+)\s*$")


def whole_session(value) -> int | None:
    """A stored session number as a whole number >= 1, or None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        number = int(value) if value.is_integer() else 0
    elif isinstance(value, str) and _WHOLE.match(value):
        number = int(_WHOLE.match(value).group(1))
    else:
        return None
    return number if number >= 1 else None


def upgrade() -> None:
    events = sa.table("events", sa.column("id", sa.Integer), sa.column("data", sa.Text))
    conn = op.get_bind()
    for row_id, data in conn.execute(sa.select(events.c.id, events.c.data)).all():
        try:
            raw = json.loads(data)
        except ValueError:
            continue
        if not isinstance(raw, dict) or "session" not in raw:
            continue
        number = whole_session(raw["session"])
        if number == raw["session"] and type(raw["session"]) is int:
            continue
        if number is None:
            del raw["session"]
        else:
            raw["session"] = number
        conn.execute(sa.update(events).where(events.c.id == row_id).values(data=json.dumps(raw, ensure_ascii=False)))


def downgrade() -> None:
    pass  # a whole number reads back as the text it was written from

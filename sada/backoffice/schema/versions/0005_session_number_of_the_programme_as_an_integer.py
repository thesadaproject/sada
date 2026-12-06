"""session number of the programme as an integer

The programme keeps each entry as JSON (`events.data`): a session number saved as text (« 3 », « 3.0 ») becomes the
whole number 3. Anything that is not a whole number from 1 to 100000 is dropped from `session` (the field is
optional), logged as a WARNING (uid, title, value) and kept as is under `session_legacy`, a key the engine ignores.
No column changes: this is a data migration, written with SQLAlchemy Core so that it runs the same on SQLite and
PostgreSQL.

Numbering: from now on `session` is the number of the FIRST occurrence of a weekly entry and each following one counts
one more. An entry that already has a `session` and a `created` stamp is therefore renumbered from `created`: its
occurrences count from the first slot after `created`. This is intended (« it was session three when the programme
was created »): the migration deliberately sets no `session_from`.

Downgrade: the integers stay integers (older code reads them back as text). The values kept in `session_legacy` are
put back under `session` when the entry has none.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-06 12:00:00.000000
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger(__name__)
MAX_SESSION = 100_000  # the column of an imported session is a 32-bit integer
_WHOLE = re.compile(r"^\s*\+?(\d+)(?:\.0+)?\s*$")


def whole_session(value) -> int | None:
    """A stored session number as a whole number in 1..MAX_SESSION, or None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        number = int(value) if value.is_integer() else 0
    elif isinstance(value, str) and (match := _WHOLE.match(value)):
        number = int(match.group(1))
    else:
        return None
    return number if 1 <= number <= MAX_SESSION else None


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
            value = raw.pop("session")
            if value not in (None, ""):
                log.warning(
                    "events %s (%r): session number %r is not a whole number from 1 to %d, dropped "
                    "(kept as session_legacy)",
                    raw.get("uid", row_id),
                    raw.get("title", ""),
                    value,
                    MAX_SESSION,
                )
                raw["session_legacy"] = value
        else:
            raw["session"] = number
        conn.execute(sa.update(events).where(events.c.id == row_id).values(data=json.dumps(raw, ensure_ascii=False)))


def downgrade() -> None:
    """Integers stay integers; the values dropped by `upgrade` come back from `session_legacy`."""
    events = sa.table("events", sa.column("id", sa.Integer), sa.column("data", sa.Text))
    conn = op.get_bind()
    for row_id, data in conn.execute(sa.select(events.c.id, events.c.data)).all():
        try:
            raw = json.loads(data)
        except ValueError:
            continue
        if not isinstance(raw, dict) or "session_legacy" not in raw:
            continue
        legacy = raw.pop("session_legacy")
        raw.setdefault("session", legacy)
        conn.execute(sa.update(events).where(events.c.id == row_id).values(data=json.dumps(raw, ensure_ascii=False)))

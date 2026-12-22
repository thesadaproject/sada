"""The contract shared with Sada Studio, and the slug rule it carries."""

import pytest

from sada import studio_contract
from sada.backoffice import __main__ as cli
from sada.backoffice import db


def test_the_contract_file_is_up_to_date():
    written = studio_contract.PATH.read_text(encoding="utf-8")
    assert written == studio_contract.text(), "run `python -m sada.studio_contract` and commit the file"


def test_slug_rule():
    slugs = studio_contract.build()["slug"]
    assert all(db.valid_slug(s) for s in slugs["accepted"])
    assert not any(db.valid_slug(s) for s in slugs["refused"])
    # stricter than the receivers: these would break a service or a host name
    assert not any(db.valid_slug(s) for s in ("-a", "a-", "-", "dev\n"))


def test_a_mosque_is_never_created_with_an_unreadable_slug(tmp_path):
    base = ["--db", str(tmp_path / "sada.db"), "mosque", "--name", "Mosquée Exemple", "--slug"]
    with pytest.raises(SystemExit) as refused:
        cli.main([*base, "Mosquee_Exemple"])
    assert "Mosquee_Exemple" in str(refused.value)
    assert not cli.main([*base, "exemple"])

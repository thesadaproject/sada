"""Tests for the pull request gate (tools/pr_gate.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_GATE = Path(__file__).resolve().parents[1] / "tools" / "pr_gate.py"
_spec = importlib.util.spec_from_file_location("pr_gate", _GATE)
pr_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr_gate)

GOOD_BODY = (
    "The waiting state was missing on the screen page.\n\n"
    "## Verification\n\n"
    "- `pytest tests/test_screen.py` : 12 passed\n"
)


def test_good_pr_passes():
    assert pr_gate.check("fix(screen): show waiting state before first sentence", GOOD_BODY) == []


def test_title_must_be_a_conventional_commit():
    assert any(p.startswith("title:") for p in pr_gate.check("Corrige l'écran", GOOD_BODY))
    assert any(p.startswith("title:") for p in pr_gate.check("", GOOD_BODY))
    assert pr_gate.check("feat(backoffice): add a route", GOOD_BODY) == []
    assert pr_gate.check("infra(monitoring): provisioning as code", GOOD_BODY) == []
    assert pr_gate.check("feat(live)!: drop the compositing", GOOD_BODY) == []
    assert pr_gate.check('Revert "feat(live): drop the compositing"', GOOD_BODY) == []


def test_body_needs_evidence_of_verification():
    body = "This change does the thing and nothing else at all."
    assert any("evidence" in p for p in pr_gate.check("fix: x", body))
    # A bare word, a file name or a line count is not evidence.
    for weak in (
        "This change touches `models.py` and was tested by hand on a few screens.",
        "This change adds tests and outputs the right value on every screen.",
        "This change is 200 characters shorter and removes a whole helper function.",
        "Make sure to reload the page after the change, and check the Dockerfile.",
        "This bumps the alembic dependency and the helm chart for the new release.",
    ):
        assert any("evidence" in p for p in pr_gate.check("fix: x", weak)), weak
    # A command, a result count, an HTTP status or a verification heading is.
    for strong in (
        "This change does the thing.\n\nValidated by `ansible-playbook --syntax-check`.\n",
        "This change does the thing and 14 tests passed on the module.\n",
        "The page answers status 200 after the change, and nothing else moved.\n",
        "## Verification\n\nA scenario played by hand on the preview screen.\n",
        "Tests: `tests/test_apercu_avant_dars.py` (fails without the fix).\n",
        "Tests: 10 rendering tests fail with and without this change.\n",
    ):
        assert pr_gate.check("fix: x", strong) == [], strong
    assert any("too short" in p for p in pr_gate.check("fix: x", "Too short."))


def test_local_paths_and_agent_signatures_are_blocked():
    for leak in (
        "/home/someone/dev/repo",
        "/Users/someone/project",
        r"C:\Users\someone\project",
        "Generated with [Claude Code](https://claude.com/claude-code)",
        "Co-Authored-By: Claude <noreply@anthropic.com>",
    ):
        body = GOOD_BODY + f"\nSee {leak}\n"
        assert any(p.startswith("content:") for p in pr_gate.check("fix(screen): x", body)), leak
    assert any(p.startswith("content:") for p in pr_gate.check("/home/someone/x: y", GOOD_BODY))


def test_denylist_comes_from_the_environment(monkeypatch):
    body = GOOD_BODY + "\nThanks to Ada for the report.\n"
    assert pr_gate.check("fix(screen): x", body) == []
    monkeypatch.setenv("PR_GATE_DENYLIST", "Ada, Hopper")
    problems = pr_gate.check("fix(screen): x", body)
    assert any("forbidden internal name" in p for p in problems)
    # The name itself never comes back in the log of a public CI run.
    assert not any("Ada" in p for p in problems)


def test_bots_are_skipped():
    assert pr_gate.skipped("dependabot[bot]") is not None
    assert pr_gate.skipped("app/dependabot") is not None
    assert pr_gate.skipped("Bilnaa") is None


def test_cli_accepts_values_starting_with_a_dash(tmp_path):
    body_file = tmp_path / "body.md"
    body_file.write_text(GOOD_BODY, encoding="utf-8")
    assert pr_gate.main(["--title=fix(screen): x", "--body-file", str(body_file)]) == 0
    assert pr_gate.main(["--title=-- draft", "--body-file", str(body_file)]) == 1
    assert pr_gate.main(["--title=fix(screen): x", "--body=---\n" + GOOD_BODY]) == 0
    assert pr_gate.main(["--title=oops", "--body-file", str(body_file)]) == 1
    assert pr_gate.main(["--title=oops", "--body-file", str(body_file), "--author=dependabot[bot]"]) == 0

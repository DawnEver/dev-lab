"""D218: every formatter and linter a forge part runs has its local hook row, or a stated reason it cannot."""

from __future__ import annotations

from pathlib import Path

from dev_lab.dev.githooks import forgecover
from dev_lab.dev.githooks.table import base_rows, hook_table, merge

_ROOT = Path(__file__).resolve().parents[1]


def test_every_forge_check_is_answered_once() -> None:
    """Derived from the forge's own steps: a new lint step or cargo command with no answer is red."""
    checks = set(forge_checks := forgecover.forge_checks())
    assert len(checks) == len(forge_checks)
    assert not set(forgecover.LOCAL) & set(forgecover.NOT_LOCAL)
    assert set(forgecover.LOCAL) | set(forgecover.NOT_LOCAL) == checks


def test_this_repo_runs_every_local_forge_check_as_a_hook() -> None:
    assert forgecover.uncovered(hook_table(_ROOT)) == {}


def test_cargo_fmt_is_a_base_row_at_both_stages() -> None:
    """Every family repo gets it (D218), not only the ones that declare it."""
    base = merge(base_rows(), {})
    stages = {stage for stage, hooks in base.items() if any(hook.id == 'cargo-fmt' for hook in hooks)}
    assert {'pre-commit', 'pre-push'} <= stages


def test_a_missing_row_and_an_unanswered_check_are_named(monkeypatch) -> None:
    """PLANTED CONTROL: dropping the repo's ruff row, and a forge check nobody answered, are each found by name."""
    table = {stage: tuple(h for h in hooks if h.id != 'ruff') for stage, hooks in hook_table(_ROOT).items()}
    assert 'pre-commit ruff' in forgecover.uncovered(table)['ruff check .']
    monkeypatch.setattr(forgecover, 'forge_checks', lambda: ('cargo newfmt',))
    assert 'no answer' in forgecover.uncovered(hook_table(_ROOT))['cargo newfmt']

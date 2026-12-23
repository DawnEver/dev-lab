"""A red or unrun ``tests/cargo`` on integrate/main's tip is reported as trunk debt, never a wait (user ruling D167).

D167 ("red is never a reason to refuse a landing on integrate/main") supersedes the hold of D125 (a)/D163; promote
to main still refuses a FAIL (tests/test_dev_integrate.py).
"""

from __future__ import annotations

from pathlib import Path

from _branch_repos import advance
from _forge_state import StateForge
from test_dev_forgemerge_ready import _pr

from dev_lab.dev.forgemerge import Decision, judged
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.lanepolicy import load_policy


def _red_tip(tmp_path: Path) -> tuple[Path, StateForge, int, str, str]:
    work, forge, number, head = _pr(tmp_path)
    tip = advance(work, 'integrate/main', 'Cargo.toml', '[workspace]\nmembers = []\n', 'feat: crate\n\nForge-Pull: 41')
    return work, forge, number, head, tip


def _judged(work: Path, forge: StateForge, number: int, head: str) -> Decision:
    return judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head)


def _debt(found: Decision) -> list[str]:
    return [note for note in found.notes if note.startswith('trunk debt')]


def test_an_unrun_cargo_on_the_tip_is_reported_naming_the_last_pr_and_never_held(tmp_path: Path) -> None:
    work, forge, number, head, tip = _red_tip(tmp_path)
    found = _judged(work, forge, number, head)
    (note,) = _debt(found)
    assert 'not yet run' in note
    assert '#41' in note
    assert tip[:12] in note
    assert not any(tip[:12] in wall for wall in found.missing)


def test_a_failed_cargo_tip_lands_exactly_as_a_passing_one(tmp_path: Path) -> None:
    """PLANTED CONTROL (D167): the same PR on the same tip decides the same, red tip or green; only the note differs."""
    work, forge, number, head, tip = _red_tip(tmp_path)
    status_post(forge, tip, context='tests/cargo', state='failure', description='clippy: 2 errors')
    red = _judged(work, forge, number, head)
    (note,) = _debt(red)
    assert 'failure (clippy: 2 errors)' in note
    status_post(forge, tip, context='tests/cargo', state='success', description='scope=full ran=3')
    green = _judged(work, forge, number, head)
    assert _debt(green) == []
    assert (red.missing, red.ready, red.waiting) == (green.missing, green.ready, green.waiting)


def test_a_tip_without_a_cargo_workspace_reports_nothing(tmp_path: Path) -> None:
    work, forge, number, head = _pr(tmp_path)
    assert _debt(_judged(work, forge, number, head)) == []

"""TIP-RED-STOPS-MERGES (D125 (a)): a red or unrun ``tests/cargo`` on integration's tip holds every merge but a fix."""

from __future__ import annotations

from pathlib import Path

from _branch_repos import advance
from _forge_state import StateForge
from test_dev_forgemerge_ready import _pr

from dev_lab.dev.forgemerge import judged
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.forgetipred import FIXES_RED, RULE, fixes
from dev_lab.dev.lanepolicy import load_policy


def _red_tip(tmp_path: Path) -> tuple[Path, StateForge, int, str, str]:
    work, forge, number, head = _pr(tmp_path)
    tip = advance(work, 'integrate/main', 'Cargo.toml', '[workspace]\nmembers = []\n', 'feat: crate\n\nForge-Pull: 41')
    return work, forge, number, head, tip


def _walls(work: Path, forge: StateForge, number: int, head: str) -> list[str]:
    found = judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head)
    return [wall for wall in found.missing if wall.startswith(RULE)]


def test_an_unrun_cargo_on_the_tip_holds_the_merge_naming_the_last_pr_and_both_doors(tmp_path: Path) -> None:
    work, forge, number, head, tip = _red_tip(tmp_path)
    (wall,) = _walls(work, forge, number, head)
    assert 'not yet run' in wall
    assert '#41' in wall
    assert 'revert #41' in wall
    assert f'{FIXES_RED}: {tip[:12]}' in wall


def test_a_failed_cargo_holds_and_a_passing_one_releases(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same PR on the same tip is not held once tests/cargo stands success."""
    work, forge, number, head, tip = _red_tip(tmp_path)
    status_post(forge, tip, context='tests/cargo', state='failure', description='clippy: 2 errors')
    (wall,) = _walls(work, forge, number, head)
    assert 'failure (clippy: 2 errors)' in wall
    status_post(forge, tip, context='tests/cargo', state='success', description='scope=full ran=3')
    assert _walls(work, forge, number, head) == []


def test_a_fix_pr_naming_the_red_tip_is_admitted_and_a_stale_one_is_not(tmp_path: Path) -> None:
    work, forge, number, head, tip = _red_tip(tmp_path)
    forge.pulls[number]['body'] = f'fixes the crate\n\n{FIXES_RED}: {tip[:12]}\n'
    assert _walls(work, forge, number, head) == []
    forge.pulls[number]['body'] = f'{FIXES_RED}: {"0" * 12}\n'
    assert len(_walls(work, forge, number, head)) == 1


def test_a_tip_without_a_cargo_workspace_is_never_held(tmp_path: Path) -> None:
    work, forge, number, head = _pr(tmp_path)
    assert _walls(work, forge, number, head) == []


def test_the_fix_line_matches_only_a_prefix_of_the_tip() -> None:
    tip = 'abcdef0123456789' * 2 + 'abcdef01'
    assert fixes(f'{FIXES_RED}: abcdef0', tip)
    assert not fixes(f'{FIXES_RED}: abcdef', tip)  # too short to name a commit
    assert not fixes(f'{FIXES_RED}: bbcdef0', tip)

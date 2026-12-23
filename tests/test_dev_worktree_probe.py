"""A detached MERGE-PROBE tree has a door: ``worktrees --remove NAME`` (wall: consumer #3116).

A merge probe left its detached tree mid-merge, and ``--remove`` (tracked changes), ``--salvage`` (nothing to
salvage) and ``--discard`` (not disposable) all refused it with no door. Now a tree named as a probe, detached at a
commit a ref holds, is removed with its scratch, the line saying which ref makes it safe; a detached HEAD no ref
holds is refused naming ``--salvage``, which records that HEAD on ``salvage/<name>`` so ``--remove`` then takes it.
Controls: a non-probe tree with the same tracked change keeps its refusal; a probe on a branch is no probe.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev._worktree_remove import PROBE_NAME, remove
from dev_lab.dev.famtests.visibility import plant_checkout
from dev_lab.dev.salvage import salvage

_GIT = shutil.which('git') or 'git'
_ID = ('-c', 'user.name=t', '-c', 'user.email=t@t')


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=cwd, check=check, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout.strip()


def _idle() -> tuple[Process, ...]:
    return ()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    root = plant_checkout(tmp_path, trunk='main').work
    (root / '.gitignore').write_text('output/\n.claude/\n.venv/\n', encoding='utf-8')
    (root / 'a.txt').write_text('base\n', encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, *_ID, 'commit', '-q', '-m', 'base')
    return root


def _detached(work: Path, name: str) -> Path:
    tree = work / '.claude' / 'worktrees' / name
    _git(work, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    return tree


def _half_merged(work: Path, name: str) -> Path:
    """A probe tree left mid-merge: a conflicting side branch merged in, its conflict unresolved."""
    _git(work, 'branch', 'side')
    tree = _detached(work, name)
    side = work / '.claude' / 'worktrees' / f'{name}-side-lane'
    _git(work, 'worktree', 'add', '-q', str(side), 'side')
    (side / 'a.txt').write_text('side\n', encoding='utf-8')
    _git(side, *_ID, 'commit', '-q', '-am', 'side')
    (tree / 'a.txt').write_text('probe\n', encoding='utf-8')
    _git(tree, *_ID, 'commit', '-q', '-am', 'probe')
    _git(tree, 'checkout', '-q', '--detach', 'main')
    _git(tree, *_ID, 'merge', '--no-commit', 'side', check=False)
    (tree / 'a.txt').write_text('<<<<<<< conflict\n', encoding='utf-8')
    return tree


@pytest.mark.parametrize('name', ['probe', 'merge-probe-2999', 'probe_x', 'PR-PROBE'])
def test_probe_names(name: str) -> None:
    assert PROBE_NAME.search(name)


@pytest.mark.parametrize('name', ['probes', 'reprobe', 'lane'])
def test_not_probe_names(name: str) -> None:
    assert not PROBE_NAME.search(name)


def test_a_half_merged_probe_held_by_a_ref_is_removed_saying_why(work: Path) -> None:
    tree = _half_merged(work, 'merge-probe')
    ok, line = remove(work, 'merge-probe', census=_idle)
    assert ok, line
    assert not tree.exists()
    assert 'probe tree detached at a commit' in line
    assert 'holds' in line


def test_a_non_probe_tree_with_the_same_change_keeps_its_refusal(work: Path) -> None:
    tree = _detached(work, 'base')
    (tree / 'a.txt').write_text('edited\n', encoding='utf-8')
    ok, line = remove(work, 'base', census=_idle)
    assert not ok, line
    assert tree.exists()


def test_a_probe_on_a_branch_is_no_probe(work: Path) -> None:
    tree = work / '.claude' / 'worktrees' / 'probe'
    _git(work, 'worktree', 'add', '-q', '-b', 'probe-lane', str(tree))
    (tree / 'a.txt').write_text('edited\n', encoding='utf-8')
    ok, line = remove(work, 'probe', census=_idle)
    assert not ok, line


def test_an_unheld_detached_head_is_refused_naming_salvage_which_then_opens_remove(work: Path) -> None:
    tree = _detached(work, 'probe')
    (tree / 'a.txt').write_text('unique\n', encoding='utf-8')
    _git(tree, *_ID, 'commit', '-q', '-am', 'unique')
    head = _git(tree, 'rev-parse', 'HEAD')
    ok, line = remove(work, 'probe', census=_idle)
    assert not ok
    assert '--salvage probe' in line
    assert tree.exists()
    ok, line = salvage(work, 'probe', census=_idle)
    assert ok, line
    assert _git(work, 'rev-parse', 'salvage/probe') == head
    ok, line = remove(work, 'probe', census=_idle)
    assert ok, line
    assert not tree.exists()


def test_a_clean_tree_whose_head_a_ref_holds_still_has_nothing_to_salvage(work: Path) -> None:
    _detached(work, 'probe')
    ok, line = salvage(work, 'probe', census=_idle)
    assert not ok
    assert 'nothing to salvage' in line

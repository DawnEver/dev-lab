"""``worktrees --remove`` / ``--discard`` find every tree ``git worktree list`` shows, and never hang.

The wall it closes: the door answered "0 linked worktrees named X" or "not a linked worktree" for trees git lists --
one nested under another tree's ``.claude/worktrees/``, one whose ``.venv`` is a junction, one made by ``--scratch``,
one in a repository without any remote -- and ``--remove`` in a repository with no remote ran past 120 s.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev._worktree_remove import remove
from dev_lab.dev.worktrees import main

if sys.platform == 'win32':
    import _winapi  # a junction, as a borrowed venv is

_GIT = shutil.which('git') or 'git'


def _run(cwd: Path, *args: str) -> None:
    subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _junction(link: Path, target: Path) -> None:
    if sys.platform == 'win32':
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _idle() -> tuple[Process, ...]:
    return ()


@pytest.fixture
def bare(tmp_path: Path) -> Path:
    """A repository with NO remote, ignoring ``.claude/`` and ``.venv`` (a link when lent), one commit on ``main``."""
    root = tmp_path / 'repo'
    root.mkdir()
    _run(root, 'init', '-q', '-b', 'main')
    _run(root, 'config', 'user.email', 'a@b.c')
    _run(root, 'config', 'user.name', 'a')
    (root / '.gitignore').write_text('.claude/\n.venv\n', encoding='utf-8')
    _run(root, 'add', '.gitignore')
    _run(root, 'commit', '-q', '-m', 'init')
    return root


def _timed(root: Path, name: str) -> tuple[bool, str]:
    start = time.monotonic()
    answer = remove(root, name, census=_idle, quiet_s=0)
    assert time.monotonic() - start < 60, answer
    return answer


def test_a_detached_tree_in_a_repo_without_a_remote_is_removed(bare: Path) -> None:
    tree = bare / '.claude' / 'worktrees' / 'loose'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    ok, line = _timed(bare, 'loose')
    assert ok, line
    assert not tree.exists()


def test_a_branch_tree_in_a_repo_without_a_remote_is_removed(bare: Path) -> None:
    tree = bare / '.claude' / 'worktrees' / 'lane'
    _run(bare, 'worktree', 'add', '-q', '-b', 'lane', str(tree))
    ok, line = _timed(bare, 'lane')
    assert ok, line
    assert not tree.exists()


def test_a_tree_nested_under_another_trees_home_is_found(bare: Path) -> None:
    outer = bare / '.claude' / 'worktrees' / 'outer'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(outer), 'HEAD')
    nested = outer / '.claude' / 'worktrees' / 'inner'
    _run(outer, 'worktree', 'add', '-q', '--detach', str(nested), 'HEAD')
    ok, line = _timed(bare, 'inner')
    assert ok, line
    assert not nested.exists()
    assert outer.is_dir()


def test_a_tree_is_found_by_its_path_and_a_miss_names_the_trees_there_are(bare: Path) -> None:
    tree = bare / '.claude' / 'worktrees' / 'Lane-A'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    ok, line = _timed(bare, 'no-such-tree')
    assert not ok
    assert 'Lane-A' in line, 'a miss names the linked trees there are'
    ok, line = _timed(bare, str(tree))
    assert ok, line
    assert not tree.exists()


def test_a_tree_of_another_repository_is_found_by_its_path(bare: Path, tmp_path: Path) -> None:
    other = tmp_path / 'other'
    other.mkdir()
    _run(other, 'init', '-q')
    tree = bare / '.claude' / 'worktrees' / 'loose'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    ok, line = _timed(other, str(tree))
    assert ok, line
    assert not tree.exists()


def test_discard_finds_a_scratch_tree_nested_under_another_tree(bare: Path) -> None:
    outer = bare / '.claude' / 'worktrees' / 'outer'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(outer), 'HEAD')
    sha = subprocess.run(
        [_GIT, 'rev-parse', 'HEAD'], cwd=bare, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout.strip()
    assert main(['--root', str(outer), '--scratch', 'base-for-diff', sha]) == 0
    made = outer / '.claude' / 'worktrees' / 'base-for-diff'
    found = made if made.is_dir() else bare / '.claude' / 'worktrees' / 'base-for-diff'
    assert found.is_dir()
    assert main(['--root', str(bare), '--discard', 'base-for-diff']) == 0
    assert not found.exists()


def test_the_cli_removes_in_a_repo_without_a_remote_within_its_bound(bare: Path) -> None:
    """WALL: ``--remove`` in a repository with no remote ran past 120 s; the real door, real census, bounded."""
    tree = bare / '.claude' / 'worktrees' / 'loose'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    old = time.time() - 7200
    for head in (bare / '.git' / 'worktrees').glob('*/**/*'):
        os.utime(head, (old, old))
    start = time.monotonic()
    done = subprocess.run(
        [sys.executable, '-m', 'dev_lab.dev.worktrees', '--root', str(bare), '--remove', 'loose'],
        check=False,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=110,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert time.monotonic() - start < 90
    assert not tree.exists()


def test_a_tree_whose_venv_is_a_junction_is_found(bare: Path, tmp_path: Path) -> None:
    tree = bare / '.claude' / 'worktrees' / 'linked-venv'
    _run(bare, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    target = tmp_path / 'venv-elsewhere'
    target.mkdir()
    (target / 'keep.txt').write_text('outside the tree', encoding='utf-8')
    _junction(tree / '.venv', target)
    ok, line = _timed(bare, 'linked-venv')
    assert ok, line
    assert not tree.exists()
    assert (target / 'keep.txt').is_file()

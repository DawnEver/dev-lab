"""A removed worktree's lent environment moves to the main checkout, and its borrower reads it there (2026-12-31)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import venvhandover, venvshare
from dev_lab.dev.venvpointer import BORROWED

_GIT = shutil.which('git') or 'git'


def _env(checkout: Path, name: str, lent: Path | None = None) -> Path:
    env = checkout / '.venvs' / name
    (env / 'Lib' / 'site-packages').mkdir(parents=True)
    if lent is not None:
        venvshare.point(env, lent)
    return env


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A main checkout and two linked worktrees."""
    main = tmp_path / 'main'
    main.mkdir()
    for args in (
        ['init', '-q', '-b', 'main'],
        ['-c', 'user.email=a@b.c', '-c', 'user.name=a', 'commit', '-q', '--allow-empty', '-m', 'root'],
        ['worktree', 'add', '-q', '--detach', str(tmp_path / 'one')],
        ['worktree', 'add', '-q', '--detach', str(tmp_path / 'two')],
    ):
        subprocess.run([_GIT, *args], cwd=main, check=True, capture_output=True, timeout=60)
    return main, tmp_path / 'one', tmp_path / 'two'


def test_two_worktrees_that_lend_to_each_other_can_both_go(
    trees: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, one, two = trees
    monkeypatch.setattr(venvhandover, 'removal_holders', lambda _path: ())
    lent = _env(one, 'a')
    overlay = _env(two, 'a-overlay', lent)
    _env(one, 'b-overlay', _env(two, 'b'))
    assert venvshare.lends(one)
    assert venvshare.lends(two)
    assert venvhandover.hand_over(one) == ''
    moved = main / '.venvs' / 'a'
    assert moved.is_dir()
    assert not lent.exists()
    assert (overlay / BORROWED).read_text(encoding='utf-8') == str(moved.resolve())
    assert repr(str(moved / 'Lib' / 'site-packages')) in (
        overlay / 'Lib' / 'site-packages' / venvshare.BORROW_PTH
    ).read_text(encoding='utf-8')
    assert venvshare.lends(one) == ''


def test_a_borrower_that_runs_keeps_its_lender(trees: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: the process holds the old path, so nothing moves."""
    _main, one, two = trees
    lent = _env(one, 'a')
    overlay = _env(two, 'a-overlay', lent)
    monkeypatch.setattr(venvhandover, 'removal_holders', lambda path: ('pid 7',) if path == overlay else ())
    assert 'a process runs from' in venvhandover.hand_over(one)
    assert lent.is_dir()

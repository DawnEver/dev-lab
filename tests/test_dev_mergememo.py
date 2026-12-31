"""A merge's conflicts are asked of git once, by every worktree of the repository (2026-12-31: 103 calls a judgment)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import mergeresolution
from dev_lab.dev.forgeadmission import changed_here

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    who = ('-c', 'user.name=t', '-c', 'user.email=t@t')
    return subprocess.run(
        [_GIT, '-C', str(root), *who, *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


def _commit(root: Path, text: str, message: str) -> str:
    (root / 'a.txt').write_text(text, encoding='utf-8')
    _git(root, 'add', 'a.txt')
    _git(root, 'commit', '-q', '-m', message)
    return _git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def merged(tmp_path: Path) -> tuple[Path, str, str]:
    """A repository whose head is a merge that resolved a conflict on ``a.txt`` and declared nothing; base, head."""
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    base = _commit(root, 'one', 'base')
    _git(root, 'switch', '-q', '-c', 'side')
    side = _commit(root, 'side', 'side')
    _git(root, 'switch', '-q', 'main')
    ours = _commit(root, 'ours', 'ours')
    tree = _git(root, 'rev-parse', 'HEAD^{tree}')
    head = _git(root, 'commit-tree', tree, '-p', ours, '-p', side, '-m', 'merge')
    _git(root, 'update-ref', 'refs/heads/main', head)
    return root, base, head


def test_the_second_judgment_asks_git_for_no_merge_again(
    merged: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer is the first one's, word for word: an undeclared conflict stays refused."""
    root, base, head = merged
    first = mergeresolution.unresolved(root, base, head)
    assert first
    assert first[0][0] == head

    def asked(*_args: object) -> tuple[str, ...]:
        raise AssertionError

    monkeypatch.setattr(mergeresolution, 'conflicted', asked)
    assert mergeresolution.unresolved(root, base, head) == first


def test_a_heads_paths_are_gits_where_both_ends_are_held(merged: tuple[Path, str, str]) -> None:
    root, base, head = merged
    assert changed_here(root, base, head) == ('a.txt',)
    assert changed_here(root, '', head) == (), 'the forge is asked'
    assert changed_here(root, 'f' * 40, head) == (), 'and for an end this clone lacks'

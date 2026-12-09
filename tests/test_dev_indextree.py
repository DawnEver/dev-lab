"""The merge hooks read the tree being committed without taking ``index.lock`` (v1 2026-12-07)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev import _frozen_index, indextree


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(['git', *args], cwd=root, capture_output=True, text=True, encoding='utf-8', check=True)  # noqa: S607
    return done.stdout.strip()


@pytest.fixture
def merging(tmp_path: Path) -> Path:
    """A repo with a clean merge in progress: ``main`` (frozen ``conf/a``) merged with ``side`` (``g``)."""
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'config', 'user.email', 't@example.com')
    _git(root, 'config', 'user.name', 't')
    _git(root, 'config', 'core.autocrlf', 'false')
    (root / 'conf').mkdir()
    (root / 'conf' / 'a').write_text('a\n', encoding='utf-8')
    _git(root, 'add', 'conf/a')
    _git(root, 'commit', '-qm', 'base')
    _git(root, 'switch', '-qc', 'side')
    (root / 'g').write_text('g\n', encoding='utf-8')
    _git(root, 'add', 'g')
    _git(root, 'commit', '-qm', 'side')
    _git(root, 'switch', '-q', 'main')
    (root / 'f').write_text('f\n', encoding='utf-8')
    _git(root, 'add', 'f')
    _git(root, 'commit', '-qm', 'main')
    _git(root, 'merge', '--no-commit', '-q', 'side')
    return root


def test_reads_the_tree_while_index_lock_is_held(merging: Path) -> None:
    expected = _git(merging, 'write-tree')
    lock = merging / '.git' / 'index.lock'
    lock.write_bytes(b'')
    assert indextree.index_tree(merging) == expected
    assert indextree.index_tree(merging, 'conf') == _git(merging, 'rev-parse', 'HEAD:conf')
    assert _frozen_index.index_object(merging, 'conf') == ('tree', _git(merging, 'rev-parse', 'HEAD:conf'))
    assert lock.read_bytes() == b''
    assert sorted(p.name for p in (merging / '.git').iterdir() if p.name.startswith('dev-lab-read-')) == []


def test_a_merge_commit_hook_reads_the_index_git_commits(merging: Path) -> None:
    """``git commit -a`` holds ``index.lock`` and hands the hook ``GIT_INDEX_FILE``; the hook still reads the tree."""
    hook = merging / '.git' / 'hooks' / 'commit-msg'
    out = merging.parent / 'seen'
    code = (
        'import sys; from pathlib import Path; from dev_lab.dev import indextree; '
        f'Path({out.as_posix()!r}).write_text(indextree.index_tree(Path.cwd()) + chr(10) + '
        "indextree.index_tree(Path.cwd(), 'conf'))"
    )
    exe = Path(sys.executable).as_posix()
    hook.write_text(f'#!/bin/sh\n"{exe}" -c "{code}"\n', encoding='utf-8', newline='\n')
    hook.chmod(0o755)
    (merging / 'f').write_text('f2\n', encoding='utf-8')
    src = str(Path(indextree.__file__).parents[2])
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, [src, os.environ.get('PYTHONPATH', '')]))}
    subprocess.run(['git', 'commit', '-q', '--no-edit', '-a'], cwd=merging, env=env, check=True)  # noqa: S607
    tree, conf = out.read_text(encoding='utf-8').splitlines()
    assert tree == _git(merging, 'rev-parse', 'HEAD^{tree}')
    assert conf == _git(merging, 'rev-parse', 'HEAD:conf')
    assert not (merging / '.git' / 'index.lock').exists()


def test_an_unmerged_index_names_its_door(merging: Path) -> None:
    _git(merging, 'merge', '--abort')
    (merging / 'f').write_text('mine\n', encoding='utf-8')
    _git(merging, 'commit', '-qam', 'mine')
    _git(merging, 'switch', '-qc', 'theirs', 'HEAD~1')
    (merging / 'f').write_text('theirs\n', encoding='utf-8')
    _git(merging, 'commit', '-qam', 'theirs')
    _git(merging, 'switch', '-q', 'main')
    subprocess.run(['git', 'merge', '-q', 'theirs'], cwd=merging, capture_output=True, check=False)  # noqa: S607
    with pytest.raises(indextree.IndexTreeError, match='Door: an unmerged path'):
        indextree.index_tree(merging)

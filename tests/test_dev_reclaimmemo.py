"""A remembered keep verdict is reused only while the tree's HEAD, index and holder tips are unchanged."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from dev_lab.dev.reclaimmemo import Memo, branch_tips, key

_GIT = shutil.which('git') or 'git'


def _git(cwd: Path, *args: str) -> None:
    subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    main = tmp_path / 'main'
    main.mkdir()
    _git(main, 'init', '-q', '-b', 'main')
    _git(main, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'a')
    tree = tmp_path / 'lane'
    _git(main, 'worktree', 'add', '-q', '-b', 'lane', str(tree))
    return main, tree


def test_the_key_changes_with_head_and_with_a_holder_tip(tmp_path: Path) -> None:
    main, tree = _repo(tmp_path)
    holders = ('refs/heads/main',)
    first = key(tree, branch_tips(main), holders)
    assert first
    assert key(tree, branch_tips(main), holders) == first
    _git(tree, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'b')
    moved = key(tree, branch_tips(main), holders)
    assert moved != first
    _git(main, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'c')
    assert key(tree, branch_tips(main), holders) != moved


def test_only_a_matching_stamp_recalls_and_the_memo_survives_a_save(tmp_path: Path) -> None:
    memo = Memo.load(tmp_path / 'memo.json')
    memo.remember('trees', tmp_path, 'k1', 'not landed')
    memo.save()
    again = Memo.load(tmp_path / 'memo.json')
    assert again.recall('trees', tmp_path, 'k1') == 'not landed'
    assert again.recall('trees', tmp_path, 'k2') is None
    assert again.recall('trees', tmp_path, '') is None
    again.remember('trees', tmp_path, 'k2', '')
    assert again.recall('trees', tmp_path, 'k1') is None

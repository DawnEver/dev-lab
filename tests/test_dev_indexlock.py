"""``dev_lab.dev.indexlock`` -- a git index lock nothing holds is cleared past its bound; a held or young one never is.

A hook killed at its deadline can leave ``.git/index.lock`` (or a worktree's) behind with no git process holding it,
and every later git change refuses on it.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from lab_commons.census import Process

from dev_lab.dev import indexlock, walls

_GIT = shutil.which('git') or 'git'
_WHO = {'GIT_AUTHOR_NAME': 'a', 'GIT_AUTHOR_EMAIL': 'a@a', 'GIT_COMMITTER_NAME': 'a', 'GIT_COMMITTER_EMAIL': 'a@a'}


def _repo(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / 'repo'
    subprocess.run([_GIT, 'init', '-q', str(root)], check=True)
    subprocess.run(
        [_GIT, '-C', str(root), 'commit', '-q', '--allow-empty', '-m', 'x'], check=True, env=os.environ | _WHO
    )
    tree = tmp_path / 'wt'
    subprocess.run([_GIT, '-C', str(root), 'worktree', 'add', '-q', '--detach', str(tree)], check=True)
    main, side = root / '.git' / 'index.lock', root / '.git' / 'worktrees' / 'wt' / 'index.lock'
    for lock in (main, side):
        lock.write_bytes(b'')
    return root, main, side


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_an_old_unheld_index_lock_is_cleared_in_the_repo_and_its_worktrees(tmp_path: Path) -> None:
    root, main, side = _repo(tmp_path)
    _age(main, 3600.0)
    _age(side, 3600.0)
    lines = indexlock.clear(root, census=lambda: ())
    assert not main.exists()
    assert not side.exists()
    assert len(lines) == 2
    assert all(line.startswith('cleared') for line in lines)


def test_a_young_lock_or_one_a_git_process_may_hold_is_kept(tmp_path: Path) -> None:
    root, main, side = _repo(tmp_path)
    _age(side, 3600.0)
    git = Process(5, 1, 'C:/git/bin/git.exe', 'git commit', 10.0, str(tmp_path / 'wt'))
    lines = indexlock.clear(root, census=lambda: (git,))
    assert main.exists(), 'younger than the bound: a git verb may be mid-write'
    assert side.exists(), 'a git process runs in that repo'
    assert any('git process' in line for line in lines)
    (line,) = indexlock.clear(root, census=lambda: ())  # once the git process is gone; the young one is not listed
    assert str(side) in line
    assert main.exists()


def test_gits_refusal_on_a_lock_names_the_door() -> None:
    said = "fatal: Unable to create 'D:/r/.git/index.lock': File exists.\n\nAnother git process seems to be running"
    assert indexlock.DOOR in indexlock.remedy(said)
    assert indexlock.remedy('fatal: not a git repository') == ''


def test_the_post_tool_hook_hands_the_door_when_git_refuses_on_a_lock(tmp_path: Path, capsys) -> None:
    payload = {
        'session_id': 's',
        'cwd': str(tmp_path),
        'tool_name': 'Bash',
        'tool_input': {'command': 'git commit -m x'},
        'error': "fatal: Unable to create 'D:/r/.git/index.lock': File exists.",
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert indexlock.DOOR in capsys.readouterr().out

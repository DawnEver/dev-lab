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


def test_a_stale_packed_refs_lock_is_cleared_and_a_live_git_keeps_it(tmp_path: Path) -> None:
    """2026-12-23: one left behind refused every branch deletion of a repository for two hours."""
    root, _main, _side = _repo(tmp_path)
    lock = root / '.git' / 'packed-refs.lock'
    lock.write_bytes(b'')
    assert indexlock.clear(root, census=lambda: ()) == (), 'younger than the bound'
    _age(lock, 3600.0)
    git = Process(5, 1, 'C:/git/bin/git.exe', 'git pack-refs', 10.0, str(root))
    indexlock.clear(root, census=lambda: (git,))
    assert lock.exists()
    (line,) = indexlock.clear(root, census=lambda: ())
    assert line.startswith('cleared')
    assert not lock.exists()
    said = "error: could not delete references: Unable to create 'D:/r/.git/packed-refs.lock': File exists."
    assert indexlock.DOOR in indexlock.remedy(said), "the lock is the repository's, no lane owns it"


def test_gits_refusal_on_a_lock_names_the_door() -> None:
    said = "fatal: Unable to create 'D:/r/.git/index.lock': File exists.\n\nAnother git process seems to be running"
    assert indexlock.LANE_DOOR in indexlock.remedy(said)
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
    assert indexlock.LANE_DOOR in capsys.readouterr().out


def _lanes(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A repo with two lanes: (lane wt, its index lock, the other lane's index lock), every lock zero-byte."""
    root, _main, side = _repo(tmp_path)
    other = tmp_path / 'other'
    subprocess.run([_GIT, '-C', str(root), 'worktree', 'add', '-q', '-b', 'o', str(other)], check=True)
    theirs = root / '.git' / 'worktrees' / 'other' / 'index.lock'
    theirs.write_bytes(b'')
    return tmp_path / 'wt', side, theirs


def test_a_lane_reap_clears_only_that_lanes_stale_locks(tmp_path: Path) -> None:
    lane, mine, theirs = _lanes(tmp_path)
    head = mine.parent / 'HEAD.lock'
    head.write_bytes(b'')
    lines = indexlock.reap(lane, census=lambda: ())
    assert not mine.exists(), 'zero-byte and unheld: stale whatever its age'
    assert not head.exists(), "the lane's own ref lock goes too"
    assert theirs.exists(), "another lane's lock is never touched"
    assert (tmp_path / 'repo' / '.git' / 'index.lock').exists(), "the main checkout's lock is not this lane's"
    assert all(line.startswith('cleared') for line in lines)


def test_a_lane_reap_keeps_a_lock_a_live_process_in_the_lane_may_hold(tmp_path: Path) -> None:
    lane, mine, _theirs = _lanes(tmp_path)
    writer = Process(7, 2, 'C:/git/bin/git.exe', 'git commit -m wip', 10.0, str(lane))
    lines = indexlock.reap(lane, census=lambda: (writer,), me=1)
    assert mine.exists()
    assert any('pid 7' in line and 'git commit -m wip' in line for line in lines), 'the refusal names the holder'


def test_a_lane_reap_never_counts_its_own_launch_family_as_the_holder(tmp_path: Path) -> None:
    """v1#2033: ``uv run`` (args differ from the python it spawns) sat in the lane and refused the reap itself."""
    lane, mine, _theirs = _lanes(tmp_path)
    shell = Process(3, 2, 'C:/Windows/System32/cmd.exe', 'cmd /c uv run ...', 30.0, str(lane))
    uv = Process(4, 3, 'C:/uv/uv.exe', 'uv run python -m dev_lab.dev.indexlock reap --lane .', 9.0, str(lane))
    me = Process(5, 4, 'C:/py/python.exe', 'python -m dev_lab.dev.indexlock reap --lane .', 8.0, str(lane))
    child = Process(6, 5, 'C:/git/bin/git.exe', 'git rev-parse --absolute-git-dir', 0.1, str(lane))
    rows = (shell, uv, me, child)
    lines = indexlock.reap(lane, census=lambda: rows, me=5)
    assert not mine.exists(), 'the asker, its ancestors and its children hold nothing'
    assert all(line.startswith('cleared') for line in lines)

    other = Process(9, 2, 'C:/git/bin/git.exe', 'git commit -m real', 1.0, str(lane))
    mine.write_bytes(b'')
    lines = indexlock.reap(lane, census=lambda: (*rows, other), me=5)
    assert mine.exists(), 'the planted control: an unrelated writer in the lane still refuses'
    assert any('pid 9' in line and 'git commit -m real' in line for line in lines)


def test_a_lane_reap_keeps_a_young_lock_with_content(tmp_path: Path) -> None:
    lane, mine, _theirs = _lanes(tmp_path)
    mine.write_bytes(b'DIRC')
    assert indexlock.reap(lane, census=lambda: ()) == ()
    assert mine.exists(), 'written within the bound: a verb may be mid-write'
    _age(mine, 3600.0)
    indexlock.reap(lane, census=lambda: ())
    assert not mine.exists(), 'past its bound'


def test_the_lane_door_runs_from_the_cli(tmp_path: Path, monkeypatch) -> None:
    lane, mine, theirs = _lanes(tmp_path)
    monkeypatch.setattr(indexlock, 'processes', lambda: ())
    assert indexlock.main(['reap', '--lane', str(lane)]) == 0
    assert not mine.exists()
    assert theirs.exists()

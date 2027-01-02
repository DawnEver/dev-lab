"""``dev_lab.dev.pushnow``: every commit of a task's branch reaches origin, and what does not is said."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest
from lab_commons.census import Process

from dev_lab.dev import liverun, pushnow

_GIT = shutil.which('git') or 'git'

if TYPE_CHECKING:
    from pathlib import Path


def _git(root: Path, *args: str) -> str:
    who = ('-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false')
    return subprocess.run([_GIT, '-C', str(root), *who, *args], capture_output=True, text=True, encoding='utf-8',
                          check=True).stdout.strip()  # fmt: skip


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone of an empty origin with one pushed commit on ``main``."""
    origin, root = tmp_path / 'origin.git', tmp_path / 'repo'
    subprocess.run([_GIT, 'init', '-q', '--bare', str(origin)], check=True)
    subprocess.run([_GIT, 'init', '-q', '-b', 'main', str(root)], check=True)
    _git(root, 'remote', 'add', 'origin', str(origin))
    _git(root, 'config', 'core.hooksPath', os.devnull)
    _git(root, 'commit', '-q', '--allow-empty', '-m', 'one')
    _git(root, 'push', '-q', 'origin', 'main')
    return root


def _commit(repo: Path, branch: str) -> str:
    if _git(repo, 'branch', '--show-current') != branch:
        _git(repo, 'switch', '-q', '-c', branch)
    _git(repo, 'commit', '-q', '--allow-empty', '-m', branch)
    return _git(repo, 'rev-parse', 'HEAD')


def _really(root: Path, branch: str) -> tuple[int, str]:
    to = f'refs/heads/{branch}:{pushnow.place(branch)[0]}'
    done = subprocess.run([_GIT, '-C', str(root), 'push', 'origin', to], capture_output=True, text=True,
                          encoding='utf-8', check=False)  # fmt: skip
    return done.returncode, done.stderr


def test_a_side_branch_is_pushed_at_once_with_the_commit_made_meanwhile(repo: Path) -> None:
    _commit(repo, 'pr/t/work')
    pushes: list[str] = []

    def push(root: Path, branch: str) -> tuple[int, str]:
        pushes.append(_git(root, 'rev-parse', branch))
        answer = _really(root, branch)
        if len(pushes) == 1:
            _commit(root, branch)
        return answer

    assert pushnow.run(repo, 'pr/t/work', push=push) == 0
    assert len(pushes) == 2
    tip = _git(repo, 'rev-parse', 'pr/t/work')
    assert _git(repo, 'ls-remote', 'origin', 'refs/lanes/t/work').split() == [tip, 'refs/lanes/t/work']
    assert not _git(repo, 'ls-remote', '--heads', 'origin', 'pr/t/work'), 'a task has one branch on origin'
    assert _git(repo, 'rev-parse', 'refs/remotes/lanes/t/work') == tip
    assert pushnow.unpublished(repo) == []


def test_an_integration_branch_waits_until_its_head_stands_still_and_holds_no_tree(repo: Path, tmp_path: Path) -> None:
    """Its push starts a round. The REAL waiter runs: the head moves once meanwhile, so the wait starts over.

    2026-12-31: the first wait ran in the lane on its interpreter and refused the lane's own merge for ten minutes.
    """
    first = _commit(repo, 'pr/t/integration')
    said, beat = tmp_path / 'said', tmp_path / 'beat'
    push = [sys.executable, '-c', f'import time; open({str(said)!r}, "w").write(str(time.time()))']
    order = {
        'git': _GIT, 'repository': str(repo / '.git'), 'ref': 'refs/heads/pr/t/integration', 'settled': 4,
        'look': 0.5, 'beat': str(beat), 'root': str(repo), 'push': push,
    }  # fmt: skip
    argv = [str(pushnow._base_python()), '-I', '-c', pushnow._WAITER, '--order', json.dumps(order)]
    waiter = subprocess.Popen(argv, cwd=tmp_path)
    while not beat.exists():
        time.sleep(0.05)
    second = subprocess.run(argv, cwd=tmp_path, check=False)
    assert (second.returncode, said.exists()) == (0, False), 'a second waiter leaves at once and pushes nothing'
    moved = time.time()
    assert _commit(repo, 'pr/t/integration') != first
    assert waiter.wait(timeout=60) == 0
    assert float(said.read_text(encoding='utf-8')) >= moved + 3.5
    assert not beat.exists()


def test_a_refused_push_is_said_until_origin_holds_the_branch(repo: Path) -> None:
    _commit(repo, 'pr/t/work')
    assert pushnow.run(repo, 'pr/t/work', push=lambda *_a: (1, 'REFUSED: a wall\nDoor: do this')) == 1
    [said] = pushnow.refused(repo)
    assert 'REFUSED: a wall' in said
    assert 'Door: do what it names, then python -m dev_lab.dev.pushnow run pr/t/work' in said
    assert pushnow.run(repo, 'pr/t/work', push=_really) == 0
    assert pushnow.refused(repo) == []


def test_the_census_names_every_branch_no_remote_holds_worktree_or_not(repo: Path) -> None:
    tip = _commit(repo, 'pr/t/old')
    _git(repo, 'switch', '-q', 'main')
    _git(repo, 'branch', 'pr/t/landed')
    assert [(one.branch, one.sha) for one in pushnow.unpublished(repo)] == [('pr/t/old', tip)]


def test_what_the_machine_does_not_push(repo: Path) -> None:
    assert pushnow.pushable(repo) == '', 'a trunk'
    _commit(repo, 'feat/x')
    assert pushnow.pushable(repo) == '', 'a branch that names no task'
    _commit(repo, 'lane/t/x')
    assert pushnow.pushable(repo) == 'lane/t/x'
    assert pushnow.place('lane/t/x')[0] == pushnow.place('pr/t/x')[0] == 'refs/lanes/t/x', 'kept, never as a branch'
    _commit(repo, 'pr/t/work')
    assert pushnow.pushable(repo) == 'pr/t/work', 'planted control'
    (repo / '.git' / 'MERGE_HEAD').write_text('0' * 40, encoding='utf-8')
    assert pushnow.pushable(repo) == '', 'a merge in progress'
    (repo / '.git' / 'MERGE_HEAD').unlink()
    _git(repo, 'switch', '-q', '--detach')
    assert pushnow.pushable(repo) == '', 'a detached tree'


def test_a_commit_starts_one_push_and_a_pushed_branch_none(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[Path, list[str], Path | None]] = []

    def detach(root: Path, args: list[str], *, python: Path | None = None) -> None:
        started.append((root, args, python))

    monkeypatch.setattr(pushnow.backgroundrun, 'detach_argv', detach)
    _commit(repo, 'pr/t/work')
    assert pushnow.start(repo) == 'pr/t/work'
    assert started.pop() == (repo, ['-m', 'dev_lab.dev.pushnow', 'run', 'pr/t/work'], None)
    assert pushnow.run(repo, 'pr/t/work', push=_really) == 0
    assert (pushnow.start(repo), started) == ('', [])
    _commit(repo, 'pr/t/integration')
    assert pushnow.start(repo) == 'pr/t/integration'
    [(where, argv, python)] = started
    assert python is not None
    assert not python.is_relative_to(sys.prefix), 'the wait stands on no environment of a checkout'
    assert json.loads(argv[-1])['push'][-3:] == ['dev_lab.dev.pushnow', 'run', 'pr/t/integration']
    command = subprocess.list2cmdline([str(python), *argv])
    waiting = Process(7, 1, str(python), command, 60.0, str(where))
    assert not liverun.reads_tree(waiting, repo), 'the wait is no run of the tree: a merge goes on beside it'
    held = Process(7, 1, str(python), f'{command} {repo.as_posix()}', 60.0, str(where))
    assert liverun.reads_tree(held, repo), 'PLANTED CONTROL: the worktree among its words, as until 2027-01-01'

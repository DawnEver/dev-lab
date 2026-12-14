"""A DRY RUN NEVER WRITES OR PUBLISHES (2026-12-07: ``--dry-run backlog add`` committed and pushed row B10).

Every writing verb run with ``--dry-run`` leaves the ledger's HEAD, working tree and lock file as they were and calls
no publish; the one guard (:func:`dev_lab.dev._task_io.dry_run`) refuses a commit or publish that a verb lets through.
conftest gives each test its own machine home, so the ledger planted here is ``<tmp>/repos/tasks``.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import _task_io, task, taskbacklog, taskpublish
from dev_lab.dev._task_io import TaskRefused

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's1'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    root = plant_ledger()
    open_task(root, 'toolchain')
    task.append('toolchain', 'open-item', 'port', date='2026-12-07')
    taskbacklog.add(root, 'toolchain', 'first', source='#1', estimate='1d')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', 'seed')
    return root


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []

    def spy(root: Path) -> None:
        calls.append(root)

    monkeypatch.setattr(taskpublish, 'request', spy)
    return calls


def _state(root: Path) -> tuple[str, str, bool]:
    lock = root / '.git' / 'task.lock'
    return _git(root, 'rev-parse', 'HEAD'), _git(root, 'status', '--porcelain', '--untracked-files=all'), lock.exists()


@pytest.mark.parametrize(
    'argv',
    [
        ['backlog', 'add', 'test', '--source', '#9', '--estimate', '1d'],
        ['backlog', 'done', 'B1'],
        ['next'],
        ['open-item', 'more'],
        ['close-item', 'O1'],
        ['log', 'progress'],
        ['handoff', 'next'],
        ['decide', 'use A'],
        ['amend', '--line', '1', '- 2026-12-07 O1 open: ported', '--reason', 'typo'],
        ['request', 'open', 'other', 'a goal'],
        ['ask', 'which way?', '--kind', 'capability-drop', '--option', 'this', '--recommend', 'a'],
    ],
    ids=lambda argv: ' '.join(argv[:2]),
)
def test_a_dry_run_leaves_head_tree_and_lock_and_publishes_nothing(
    ledger: Path, published: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    before = _state(ledger)
    assert task.main(['--dry-run', *argv], cwd=work) == 0, capsys.readouterr().err
    assert 'dry-run' in capsys.readouterr().out
    assert _state(ledger) == before
    assert published == []


def test_the_same_verb_without_dry_run_commits_and_publishes(
    ledger: Path, published: list[Path], tmp_path: Path
) -> None:
    """PLANTED CONTROL: the guard is the dry run, not a broken writer."""
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    head = _state(ledger)[0]
    assert task.main(['backlog', 'add', 'test', '--source', '#9', '--estimate', '1d'], cwd=work) == 0
    assert _state(ledger)[0] != head
    assert published == [ledger]


def test_the_one_guard_refuses_a_commit_or_publish_a_verb_lets_through(ledger: Path) -> None:
    head = _state(ledger)[0]
    with _task_io.dry_run(on=True):
        with pytest.raises(TaskRefused, match='dry run reached the ledger commit'):
            _task_io.commit(ledger, 'chore(tasks): stray', 'toolchain/TASK.md')
        with pytest.raises(TaskRefused, match='dry run reached the ledger publish'):
            taskpublish.publish(ledger)
    assert _state(ledger)[0] == head

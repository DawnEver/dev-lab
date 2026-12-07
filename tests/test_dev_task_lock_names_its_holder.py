"""The task ledger lock names its holder, reaps a dead holder's record, and is never held across a network call.

v1: sessions met `stayed locked 30 s by another task verb` with an empty task.lock naming nobody, while each
`backlog add` held it ~3 min across a fetch that timed out. Controls: a live holder is named (never reaped); a lock
free of any record is taken silently.
"""

from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path

import pytest
from _task_ledger import plant_ledger

from dev_lab.dev import _task_io, _task_lock, taskpublish
from dev_lab.dev.servelock import held


@pytest.fixture
def root(monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(_task_io, 'LOCK_WAIT_S', 0.1)
    return plant_ledger()


def _plant_record(lock: Path, **over: object) -> None:
    rec = {'pid': os.getpid(), 'started': None, 'session': 's-42', 'verb': 'task backlog add x',
           'since': time.time() - 75, 'host': socket.gethostname(), **over}  # fmt: skip
    _task_lock.holder_path(lock).write_text(json.dumps(rec), encoding='utf-8')


def test_the_holder_records_itself_while_it_holds_and_clears_on_release(root: Path) -> None:
    lock = root / '.git' / 'task.lock'
    with _task_io.locked(root):
        mine = _task_lock.read(lock)
        assert mine is not None
        assert mine.pid == os.getpid()
        assert mine.host == socket.gethostname()
        assert mine.verb
    assert _task_lock.read(lock) is None


def test_the_refusal_names_the_live_holder_its_hold_time_and_session(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lock = root / '.git' / 'task.lock'
    with held(lock) as mine:
        assert mine
        _plant_record(lock)  # a live holder: this very process
        with pytest.raises(_task_io.TaskRefused) as refused, _task_io.locked(root):
            pass
    said = str(refused.value)
    assert f'pid {os.getpid()}' in said
    assert 'session s-42' in said
    assert 'task backlog add x' in said
    assert 'holding it 7' in said  # ~75 s
    assert 'ask session s-42' in said
    assert 'stop the verb' not in said
    err = capsys.readouterr().err
    assert err.count('waiting up to') == 1, 'the wait is announced once'
    assert _task_lock.read(lock) is not None, 'a live holder is never reaped'


def test_a_dead_holders_record_is_reaped_in_one_line(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip('psutil')
    lock = root / '.git' / 'task.lock'
    _plant_record(lock, pid=2**22 + 7)  # no such pid
    with _task_io.locked(root):
        assert _task_lock.read(lock).pid == os.getpid()  # type: ignore[union-attr]
    assert 'reaped the stale ledger lock record' in capsys.readouterr().err


def test_a_reused_pid_is_not_the_holder(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip('psutil')
    lock = root / '.git' / 'task.lock'
    with held(lock):
        _plant_record(lock, started=1.0)  # this pid, but a start time it never had
        with pytest.raises(_task_io.TaskRefused, match='unrecorded process'), _task_io.locked(root):
            pass
    assert 'pid reused' in capsys.readouterr().err


def test_a_commit_publishes_only_after_the_lock_is_released(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = root / '.git' / 'task.lock'
    seen: list[bool] = []

    def publish(_where: Path) -> None:
        with held(lock) as free:  # another process could take it: the network runs outside the lock
            seen.append(free)

    monkeypatch.setattr(taskpublish, 'publish', publish)
    monkeypatch.setattr(_task_io, 'git', lambda *_a: (0, ''))
    with _task_io.locked(root):
        _task_io.commit(root, 'chore(tasks): x', 'x.md')
        assert seen == [], 'no publish under the lock'
    assert seen == [True]

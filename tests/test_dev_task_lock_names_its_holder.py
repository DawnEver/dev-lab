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
from types import SimpleNamespace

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


class _Process:
    """``psutil.Process`` of the planted :func:`planted_psutil`: this process alone exists, started :data:`_BOOT`."""

    def __init__(self, pid: int) -> None:
        if pid != os.getpid():
            raise OSError(pid)

    def create_time(self) -> float:
        return _BOOT


_BOOT = time.time() - 300


@pytest.fixture
def planted_psutil(monkeypatch: pytest.MonkeyPatch) -> None:
    """A planted psutil (the real one is declared nowhere): the reaping logic is measured on every kit."""
    fake = SimpleNamespace(pid_exists=lambda pid: pid == os.getpid(), Process=_Process, Error=OSError)
    monkeypatch.setattr(_task_lock, 'psutil_module', lambda: fake)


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


@pytest.mark.usefixtures('planted_psutil')
def test_a_dead_holders_record_is_reaped_in_one_line(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lock = root / '.git' / 'task.lock'
    _plant_record(lock, pid=2**22 + 7)  # no such pid
    with _task_io.locked(root):
        assert _task_lock.read(lock).pid == os.getpid()  # type: ignore[union-attr]
    assert 'reaped the stale ledger lock record' in capsys.readouterr().err


@pytest.mark.usefixtures('planted_psutil')
def test_a_reused_pid_is_not_the_holder(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lock = root / '.git' / 'task.lock'
    with held(lock):
        _plant_record(lock, started=1.0)  # this pid, but a start time it never had
        with pytest.raises(_task_io.TaskRefused, match='unrecorded process'), _task_io.locked(root):
            pass
    assert 'pid reused' in capsys.readouterr().err


def test_a_commit_publishes_only_after_the_lock_is_released(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = root / '.git' / 'task.lock'
    seen: list[bool] = []

    def request(_where: Path) -> None:
        with held(lock) as free:  # another process could take it: the network runs outside the lock
            seen.append(free)

    monkeypatch.setattr(taskpublish, 'request', request)
    monkeypatch.setattr(_task_io, 'git', lambda *_a: (0, ''))
    with _task_io.locked(root):
        _task_io.commit(root, 'chore(tasks): x', 'x.md')
        assert seen == [], 'no publish under the lock'
    assert seen == [True]


def test_waiters_are_served_first_come_first_served(root: Path) -> None:
    """A burst of writers: the head of the live line takes the lock; one behind it waits even when the lock is free."""
    lock = root / '.git' / 'task.lock'
    first = _task_lock.enqueue(lock)
    time.sleep(0.001)
    second = _task_lock.enqueue(lock)
    assert _task_lock.ahead(lock, first) == 0
    assert _task_lock.ahead(lock, second) == 1, 'the later arrival waits behind the earlier one'
    first.unlink()
    assert _task_lock.ahead(lock, second) == 0, 'the control: served, the next in line is at the head'


def test_a_dead_waiters_ticket_is_reaped_and_never_blocks_the_line(root: Path) -> None:
    lock = root / '.git' / 'task.lock'
    line = lock.with_name(lock.name + '.queue')
    line.mkdir(parents=True, exist_ok=True)
    dead = line / f'{1:020d}-{2**22 + 7}'  # arrived first, its pid long gone
    dead.touch()
    mine = _task_lock.enqueue(lock)
    assert _task_lock.ahead(lock, mine) == 0
    assert not dead.exists()


def test_a_queued_waiter_past_its_bound_names_holder_pid_verb_hold_time_and_its_place(root: Path) -> None:
    lock = root / '.git' / 'task.lock'
    ahead_of_me = _task_lock.enqueue(lock)  # this live pid queued first: the waiter below stays behind it
    _plant_record(lock)
    with held(lock) as mine:
        assert mine
        with pytest.raises(_task_io.TaskRefused) as refused, _task_io.locked(root):
            pass
    said = str(refused.value)
    assert f'pid {os.getpid()}' in said
    assert '`task backlog add x`' in said
    assert 'holding it 7' in said  # planted 75 s ago
    assert '1 waiter(s) were still ahead in line' in said
    ahead_of_me.unlink()
    assert not list(lock.with_name(lock.name + '.queue').iterdir()), 'the refused waiter took its ticket with it'


def test_the_bound_is_minutes_not_thirty_seconds() -> None:
    """v1 2026-12-07: writers refused at 30 s while a publish held the lock; a hold is now a local commit."""
    assert _task_io.LOCK_WAIT_S >= 120


@pytest.mark.parametrize('refusals', [2, None])
def test_the_removal_of_a_file_another_process_reads_asks_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, refusals: int | None
) -> None:
    """2027-01-02, Windows: a reader had the record open, and the ledger's publisher ended on it.

    PLANTED CONTROL: one that stays open is refused, never waited on for ever.
    """
    held = tmp_path / 'held'
    held.write_text('x', encoding='utf-8')
    real, asked = Path.unlink, []

    def unlink(path: Path, **how: bool) -> None:
        asked.append(path)
        if refusals is None or len(asked) <= refusals:
            raise PermissionError(13, 'in use', str(path))
        real(path, **how)

    monkeypatch.setattr(Path, 'unlink', unlink)
    monkeypatch.setattr(_task_lock, 'UNLINK_S', 30.0 if refusals else 0.0)
    if refusals is None:
        with pytest.raises(PermissionError):
            _task_lock.unlink(held, sleep=lambda _s: None)
        return
    _task_lock.unlink(held, sleep=lambda _s: None)
    assert not held.exists()
    assert len(asked) == refusals + 1

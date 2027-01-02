"""The task ledger's write lock NAMES ITS HOLDER, for :func:`dev_lab.dev._task_io.locked`.

The lock itself is the OS lock :func:`dev_lab.dev.servelock.held` takes on ``<ledger>/.git/task.lock``; the OS frees
it when its holder dies, however it dies. That lock says nothing about WHO holds it (Windows locks the file's first
byte, so no reader can even read it), so the holder writes a sidecar, ``task.lock.holder``: its pid, its process
start time (a reused pid is not the holder), its session, its verb with arguments, when it took the lock and on which
host. The holder deletes the record on release.

* :func:`record` -- written by the process that took the lock; a record left by a holder that died (pid gone, or
  alive with another start time) is reaped first, said in one line;
* :func:`describe` -- who holds it and for how long, said by a waiter and by the refusal at the end of the wait;
* :func:`release` -- the holder's own record removed;
* :func:`enqueue`, :func:`ahead` -- THE WAITERS' LINE: a ticket per waiter in ``task.lock.queue/``, named by its
  arrival (ns) and pid; a waiter tries the lock only when no live ticket precedes its own (FIFO). A ticket whose pid
  is gone is reaped by whoever reads the line.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import os
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev.native_session import current
from dev_lab.supervise.reading import psutil_module

__all__ = [
    'VERB_MAX',
    'Holder',
    'ahead',
    'describe',
    'enqueue',
    'gone',
    'holder_path',
    'read',
    'record',
    'release',
    'unlink',
]

#: How much of a holder's command line its record keeps.
VERB_MAX: Final = 200


@dataclass(frozen=True)
class Holder:
    """Who took the ledger lock: enough to tell it alive, to name it, and to ask its session."""

    pid: int
    started: float | None
    session: str
    verb: str
    since: float
    host: str

    def said(self, now: float | None = None) -> str:
        held = max(0.0, (time.time() if now is None else now) - self.since)
        at = dt.datetime.fromtimestamp(self.since, dt.UTC).strftime('%H:%M:%SZ')
        who = f'session {self.session}' if self.session else 'no session'
        return f'pid {self.pid} on {self.host} ({who}, `{self.verb}`), holding it {held:.0f} s since {at}'


def holder_path(lock: Path) -> Path:
    """The sidecar beside *lock* that names its holder."""
    return lock.with_name(lock.name + '.holder')


def _started(pid: int) -> float | None:
    psutil = psutil_module()
    if psutil is None:
        return None
    try:
        return float(psutil.Process(pid).create_time())
    except psutil.Error, OSError:
        return None


def _me() -> Holder:
    verb = ' '.join([Path(sys.argv[0]).name if sys.argv else 'python', *sys.argv[1:]])
    if len(verb) > VERB_MAX:
        verb = verb[: VERB_MAX - 3] + '...'
    pid = os.getpid()
    return Holder(pid, _started(pid), current(), verb, time.time(), socket.gethostname())


def read(lock: Path) -> Holder | None:
    """The holder *lock*'s record names; ``None`` when there is no readable record."""
    try:
        raw = json.loads(holder_path(lock).read_text(encoding='utf-8'))
        return Holder(
            int(raw['pid']),
            None if raw.get('started') is None else float(raw['started']),
            str(raw.get('session', '')),
            str(raw.get('verb', '')),
            float(raw['since']),
            str(raw.get('host', '')),
        )
    except OSError, ValueError, KeyError, TypeError:
        return None


def gone(holder: Holder) -> str | None:
    """Why *holder* no longer runs (``'dead'``, ``'pid reused'``), or ``None`` when it runs or that cannot be told."""
    if holder.host != socket.gethostname():
        return None
    psutil = psutil_module()
    if psutil is None:
        return None
    if not psutil.pid_exists(holder.pid):
        return 'dead'
    now = _started(holder.pid)
    if holder.started is not None and now is not None and abs(now - holder.started) > 1.0:
        return 'pid reused'
    return None


#: How long a small file another process has open is asked for again before its removal is refused, in seconds.
UNLINK_S: Final = 3.0


def unlink(path: Path, *, sleep: Callable[[float], None] = time.sleep) -> None:
    """Remove *path* if it is there, asking again for :data:`UNLINK_S`: Windows refuses it while any reader has it open.

    Measured 2027-01-02: the ledger's publisher ended on such a reader and its push waited for the next write.
    """
    until = time.monotonic() + UNLINK_S
    while True:
        try:
            path.unlink(missing_ok=True)
        except PermissionError:
            if time.monotonic() >= until:
                raise
            sleep(0.05)
        else:
            return


def _reap(lock: Path, holder: Holder, why: str) -> None:
    with contextlib.suppress(PermissionError):
        unlink(holder_path(lock))
    emit(f'[task] reaped the stale ledger lock record of {holder.said()} -- its holder is {why}', err=True)


def record(lock: Path) -> None:
    """Name this process as *lock*'s holder; a record a dead holder left is reaped first, in one line."""
    if (left := read(lock)) is not None:
        _reap(lock, left, gone(left) or 'gone (the OS freed its lock)')
    me = _me()
    holder_path(lock).write_text(json.dumps(dataclasses.asdict(me)), encoding='utf-8')


def release(lock: Path) -> None:
    """Remove this process's record of holding *lock*; one that stays open elsewhere is left for the next to reap."""
    if (mine := read(lock)) is not None and mine.pid == os.getpid():
        with contextlib.suppress(PermissionError):  # the OS lock is what frees the ledger, never this record
            unlink(holder_path(lock))


def describe(lock: Path) -> tuple[str, str]:
    """Who holds *lock* and the door to it: ``(holder, door)``, both sentences for a waiter or a refusal.

    A record whose holder is dead or whose pid was reused is reaped (one line): the OS lock is then held by some
    other, unrecorded process.
    """
    holder = read(lock)
    if holder is not None and (why := gone(holder)):
        _reap(lock, holder, why)
        holder = None
    if holder is None:
        return (
            'an unrecorded process (no live holder record: a verb from before the record, or one that just exited)',
            'retry; the OS frees the lock the moment its holder exits',
        )
    ask = f'ask session {holder.session} what it is doing' if holder.session else f'see what pid {holder.pid} runs'
    return holder.said(), f'wait for it to finish, then retry; or {ask}'


def _queue(lock: Path) -> Path:
    return lock.with_name(lock.name + '.queue')


def enqueue(lock: Path) -> Path:
    """Take this process's ticket in *lock*'s line: a file named by its arrival (ns) and pid; the caller removes it."""
    line = _queue(lock)
    line.mkdir(parents=True, exist_ok=True)
    ticket = line / f'{time.time_ns():020d}-{os.getpid()}'
    ticket.touch()
    return ticket


def _alive(pid: int) -> bool:
    psutil = psutil_module()
    return True if psutil is None else bool(psutil.pid_exists(pid))


#: A ticket older than this is a waiter that died without removing it: none waits past the bound, see ``LOCK_WAIT_S``.
TICKET_STALE_S: Final = 600.0


def ahead(lock: Path, ticket: Path) -> int:
    """How many live waiters arrived before *ticket*; a ticket whose pid is gone, or past its age, is reaped."""
    count = 0
    try:
        tickets = sorted(_queue(lock).iterdir(), key=lambda one: one.name)
    except OSError:
        return 0
    for one in tickets:
        if one.name >= ticket.name:
            break
        stamp, _, pid = one.name.partition('-')
        stale = stamp.isdigit() and time.time_ns() - int(stamp) > TICKET_STALE_S * 1e9
        if stale or (pid.isdigit() and not _alive(int(pid))):
            one.unlink(missing_ok=True)
            continue
        count += 1
    return count

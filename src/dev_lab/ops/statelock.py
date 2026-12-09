"""ONE EXCLUSIVE LOCK PER ROLE INVOCATION over the role's state directory, and the record naming its holder.

Parallel ssh sessions are parallel processes: the TOTP step (:mod:`dev_lab.ops.totp`), the lockout count
(:mod:`dev_lab.ops.lockout`) and the waves (:mod:`dev_lab.ops.wave`) are each a read-modify-write, and without one
lock around the whole request two sessions read the same state and both act on it -- a code spent twice, a lockout
outrun. :func:`exclusive` holds the OS lock of :func:`dev_lab.dev.servelock.held` (``fcntl.flock`` /
``msvcrt.locking``; dropped by the OS when its holder dies) on ``<state>/role.lock``, waiting for it up to a
bound rather than refusing at once, because a second session is usually a moment behind the first.

While it holds the lock, the holder writes a RECORD beside it (:func:`holder_record`, JSON: pid and its creation
stamp, what it is doing, since when, on which host) and deletes it on release. The OS lock alone decides who
holds; the record is only for display, so a refusal (:class:`StateBusy`) names the holder and the door rather than
a bare path. A record whose process is gone is stale (its holder died before deleting it) and is said to be so.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.liveness import creation_stamp, still_the_same_process

from dev_lab.dev.servelock import held

__all__ = ['WAIT_S', 'StateBusy', 'busy_message', 'exclusive', 'holder_record']

#: How long a request waits for the role lock before it is refused, in seconds.
WAIT_S: Final = 60.0
_POLL_S: Final = 0.02
_DOOR: Final = (
    'wait and retry: the OS drops role.lock when its holder exits, however it exits, so the lock cannot go stale'
)


class StateBusy(TimeoutError):
    """Another session held the role lock past :data:`WAIT_S`; the message names it and the door."""


def holder_record(state: Path) -> Path:
    """The record naming the role lock's holder: ``<state>/role.lock.holder``."""
    return state / 'role.lock.holder'


def _read(record: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(record.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return None
    return cast('dict[str, Any]', raw) if isinstance(raw, dict) else None


def busy_message(state: Path, wait_s: float) -> str:
    """Why a session waited *wait_s* in vain: who holds ``role.lock``, doing what, for how long, and the door."""
    lock = 'role.lock'  # never the state path: the message reaches an ssh caller (BREAKGLASS-ROLE-BUSY)
    found = _read(holder_record(state))
    if found is None:
        return f'{lock} was held for all of {wait_s:g} s by an unrecorded holder; {_DOOR}'
    who = f'pid {found.get("pid")} on {found.get("host", "?")} ({found.get("what", "?")})'
    try:
        age = f'{(datetime.now(UTC) - datetime.fromisoformat(str(found.get("since")))).total_seconds():.0f} s'
    except ValueError:
        age = 'an unknown time'
    pid, created = found.get('pid'), found.get('created')
    local = found.get('host') == socket.gethostname()
    if (
        local
        and isinstance(pid, int)
        and not still_the_same_process(pid, created if isinstance(created, int) else None)
    ):
        return (
            f'{lock} was held for all of {wait_s:g} s; its record names {who} since {found.get("since")}, '
            f"but that process is gone: the record is stale (its holder died before deleting it) and the lock's "
            f'current holder is unrecorded; {_DOOR}'
        )
    return f'{lock} is held by {who} since {found.get("since")} ({age}); waited {wait_s:g} s; {_DOOR}'


@contextlib.contextmanager
def exclusive(state: Path, *, what: str, wait_s: float = WAIT_S) -> Iterator[None]:
    """Hold the role's exclusive lock for the body, recorded as doing *what*; raise :class:`StateBusy` past *wait_s*."""
    state.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_s
    record = holder_record(state)
    while True:
        with held(state / 'role.lock') as got:
            if got:
                pid = os.getpid()
                mine = {
                    'pid': pid, 'created': creation_stamp(pid), 'what': what,
                    'since': datetime.now(UTC).isoformat(timespec='seconds'), 'host': socket.gethostname(),
                }  # fmt: skip
                partial = record.with_name(f'{record.name}.{pid}.tmp')
                partial.write_text(json.dumps(mine), encoding='utf-8')
                partial.replace(record)
                try:
                    yield
                finally:
                    record.unlink(missing_ok=True)
                return
        if time.monotonic() >= deadline:
            raise StateBusy(busy_message(state, wait_s))
        time.sleep(_POLL_S)

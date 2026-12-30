"""THE HEARER'S MAILBOXES: each session's inbox and each task's queue, with the read cursors over them.

:mod:`dev_lab.dev.forgefeed` writes them as it hears the forge; a session's hooks and ``task status`` read them.
A cursor is per session and persisted under the machine home, so an event read once is never replayed after either
side restarts (D319 #5); it counts COMPLETE lines only, so an event the hearer is still appending is read on the
next take rather than counted and lost (:func:`_complete`).

A take is AT-MOST-ONCE: under the session's cursor lock it re-reads the cursor, moves it past what it read with an
atomic replace (a reader never sees a truncated cursor and falls back to 0), and only then hands the events back to be
printed. A take killed after the move loses its batch rather than replaying it; a replay of old news is the worse
failure. The cursor never moves backward, so a slower concurrent take cannot rewind it.
"""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import dataclass
from pathlib import Path

from lab_commons import home as _home
from lab_commons.compute.durable import durable_text

from dev_lab.dev import native_session
from dev_lab.dev.forgethreads import feed_dir
from dev_lab.dev.servelock import held

__all__ = [
    'Event',
    'deliver',
    'keep',
    'queue',
    'sessions',
    'take_events',
    'take_task_unread',
    'take_unread',
    'task_pending',
]


@dataclass(frozen=True)
class Event:
    """One inbox event: the *line* said, and the *thread* (``<forge>#<n>``) it is about; ``''`` when none."""

    line: str
    thread: str = ''


def sessions() -> tuple[str, ...]:
    """Every session with a PR record on this machine."""
    found = _home.home() / native_session.SESSIONS
    return tuple(sorted(p.stem for p in found.glob('*.json') if native_session.valid(p.stem))) if found.is_dir() else ()


def _inbox(session: str) -> Path:
    return _home.home() / native_session.SESSIONS / f'{session}.inbox.jsonl'


def _cursor(session: str) -> Path:
    return _home.home() / native_session.SESSIONS / f'{session}.inbox.read'


def _complete(path: Path) -> list[str]:
    """*path*'s newline-terminated lines; a trailing half-written line is not one yet."""
    try:
        text = path.read_text(encoding='utf-8')
    except OSError:
        return []
    return text.split('\n')[:-1]


def deliver(session: str, line: str, *, at: float | None = None, thread: str = '') -> None:
    """Append *line* to *session*'s inbox, naming the *thread* (``<forge>#<n>``) it is about when it is about one."""
    path = _inbox(session)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {'at': time.time() if at is None else at, 'line': line} | ({'thread': thread} if thread else {})
    with path.open('a', encoding='utf-8') as out:
        out.write(json.dumps(row) + '\n')


def take_unread(session: str) -> list[str]:
    """*session*'s inbox lines not yet read, oldest first; they are marked read."""
    return [event.line for event in take_events(session)]


def take_events(session: str) -> list[Event]:
    """*session*'s inbox events not yet read, oldest first, each with its thread; marked read BEFORE returned."""
    if not native_session.valid(session):
        return []
    fresh: list[Event] = []
    for raw in _advance(_cursor(session), _complete(_inbox(session))):
        with contextlib.suppress(ValueError, TypeError, KeyError):
            row = json.loads(raw)
            fresh.append(Event(str(row['line']), str(row.get('thread') or '')))
    return fresh


#: How long a take waits for another take of the same cursor.
LOCK_WAIT_S = 10.0


def _advance(cursor: Path, lines: list[str]) -> list[str]:
    """*lines* past *cursor*; under its lock, the cursor is atomically moved past them first, never backward."""
    if len(lines) <= _count(cursor):  # the cursor never moves back: nothing new needs no lock
        return []
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        with held(cursor.with_name(cursor.name + '.lock')) as mine:
            if mine:
                done = _count(cursor)
                if len(lines) > done:
                    _replace(cursor, str(len(lines)))
                return lines[done:]
        if time.monotonic() > deadline:
            return []
        time.sleep(0.02)


def _count(cursor: Path) -> int:
    try:
        return int(cursor.read_text(encoding='utf-8').strip() or 0)
    except OSError, ValueError:
        return 0


def _replace(path: Path, text: str) -> None:
    """Write *text* to *path* atomically: a reader sees the old content or the new, never an empty file."""
    durable_text(path, text)


def queue(slug: str) -> Path:
    """Task *slug*'s queue file."""
    return feed_dir() / 'tasks' / f'{slug}.jsonl'


def task_pending(slug: str) -> list[str]:
    """Every event kept for task *slug*, oldest first; read, not consumed (``task status``)."""
    found: list[str] = []
    for raw in _complete(queue(slug)):
        with contextlib.suppress(ValueError, KeyError, TypeError):
            found.append(str(json.loads(raw)['line']))
    return found


def take_task_unread(session: str, slug: str) -> list[str]:
    """Task *slug*'s events *session* has not read yet, oldest first; marked read for *session* only."""
    if not native_session.valid(session):
        return []
    return _advance(_home.home() / native_session.SESSIONS / f'{session}.{slug}.read', task_pending(slug))


def keep(slug: str, line: str) -> None:
    """Append *line* to task *slug*'s queue."""
    queue(slug).parent.mkdir(parents=True, exist_ok=True)
    with queue(slug).open('a', encoding='utf-8') as out:
        out.write(json.dumps({'at': time.time(), 'line': line}) + '\n')

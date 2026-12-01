"""THE HEARER'S MAILBOXES: each session's inbox and each task's queue, with the read cursors over them.

:mod:`dev_lab.dev.forgefeed` writes them as it hears the forge; a session's hooks and ``task status`` read them.
A cursor is per session and persisted under the machine home, so an event read once is never replayed after either
side restarts (D319 #5); it counts COMPLETE lines only, so an event the hearer is still appending is read on the
next take rather than counted and lost (:func:`_complete`).
"""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import dataclass
from pathlib import Path

from lab_commons import home as _home

from dev_lab.dev import native_session
from dev_lab.dev.forgethreads import feed_dir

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
    """*session*'s inbox events not yet read, oldest first, each with its thread; they are marked read."""
    if not native_session.valid(session):
        return []
    lines = _complete(_inbox(session))
    try:
        done = int(_cursor(session).read_text(encoding='utf-8').strip() or 0)
    except OSError, ValueError:
        done = 0
    fresh: list[Event] = []
    for raw in lines[done:]:
        with contextlib.suppress(ValueError, TypeError, KeyError):
            row = json.loads(raw)
            fresh.append(Event(str(row['line']), str(row.get('thread') or '')))
    _cursor(session).parent.mkdir(parents=True, exist_ok=True)
    _cursor(session).write_text(str(len(lines)), encoding='utf-8')
    return fresh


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
    found = task_pending(slug)
    cursor = _home.home() / native_session.SESSIONS / f'{session}.{slug}.read'
    try:
        done = int(cursor.read_text(encoding='utf-8').strip() or 0)
    except OSError, ValueError:
        done = 0
    cursor.parent.mkdir(parents=True, exist_ok=True)
    cursor.write_text(str(len(found)), encoding='utf-8')
    return found[done:]


def keep(slug: str, line: str) -> None:
    """Append *line* to task *slug*'s queue."""
    queue(slug).parent.mkdir(parents=True, exist_ok=True)
    with queue(slug).open('a', encoding='utf-8') as out:
        out.write(json.dumps({'at': time.time(), 'line': line}) + '\n')

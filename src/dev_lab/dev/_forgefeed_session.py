"""The forge hearer's session side: hook payloads, the checkout's task and forum, a thread's unread comments.

What :mod:`dev_lab.dev.forgefeed`'s ``inbox``, ``subscribe``, ``await`` and ``session-start`` verbs read for ONE
session; the hearer itself (lock, tick, beat) stays in :mod:`dev_lab.dev.forgefeed`.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.log import emit

from dev_lab.dev import (
    _forgefeed_death,
    _forgefeed_hear,
    _forgefeed_inbox,
    datedlog,
    forgewaves,
    forumthreads,
    native_session,
    sessionfeed,
    sessionreceipt,
    sessionwake,
    taskledger,
)
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefeedstatus import RULE
from dev_lab.dev.forgeissue import issue_comments
from dev_lab.dev.forgewatch import clients_at

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from dev_lab.dev.forgeissue import IssueComment


def hook_payload(stdin: TextIO) -> dict[str, object]:
    try:
        found: object = json.load(stdin)
    except ValueError:
        return {}
    return cast('dict[str, object]', found) if isinstance(found, dict) else {}


def task_here(root: Path) -> str | None:
    """The slug of the task *root*'s checkout works on (its branch), else ``None``."""
    with contextlib.suppress(OSError, ValueError, LookupError):
        task = taskledger.task_of(root)
        if task is not None:
            return taskledger.slug_of(task)
    return None


def await_events(words: Sequence[str], *, root: Path | None = None) -> int:
    """``await``: the session first hears the task its checkout works on (:func:`hear_task`), then waits.

    What it prints is also its own record, ``output/logs/<yy>/<mm>/<dd>/forgefeed/await-<session>.log`` of *root*
    (the cwd), so a background await is read in the tree, not from the harness temp dir
    (HARNESS-OUTPUT-IS-NO-RECORD); a checkout declaring no output root keeps none.
    """
    root = Path.cwd() if root is None else root
    session = session_named(words)
    with _recorded(root, session):
        if said := hear_task(session, root):
            emit(said)
        return sessionwake.cli(words, unread=unread, catch_up=catch_up)


class _Tee(io.TextIOBase):
    """A stream writing to *console* and, line-flushed, to *record*."""

    def __init__(self, console: TextIO, record: TextIO) -> None:
        super().__init__()
        self._console, self._record = console, record

    def write(self, text: str) -> int:
        self._record.write(text)
        self._record.flush()
        return self._console.write(text)

    def flush(self) -> None:
        self._console.flush()


@contextlib.contextmanager
def _recorded(root: Path, session: str) -> Iterator[None]:
    """Tee stdout into *root*'s dated ``forgefeed`` record for *session* while the block runs."""
    try:
        name = re.sub(r'[^\w.-]', '-', session) or 'unnamed'
        path = datedlog.output_dir(root, 'forgefeed') / f'await-{name}.log'
    except datedlog.UndeclaredOutput, OSError, ValueError:
        yield
        return
    with path.open('a', encoding='utf-8') as record:
        console = sys.stdout
        sys.stdout = _Tee(console, record)
        try:
            yield
        finally:
            sys.stdout = console


def session_named(words: Sequence[str]) -> str:
    """The session ``--session <id>`` in *words* names, else the running one."""
    words = list(words)
    return words[words.index('--session') + 1] if '--session' in words[:-1] else running_session()


def hear_task(session: str, root: Path) -> str | None:
    """Subscribe *session* to the task *root*'s checkout works on when it hears no task; the one line saying so.

    A session started elsewhere, or on a branch naming no task, would await deaf to its task's board and requests
    (v1 #705); ``None`` when it already hears a task. When no task resolves, the line is the door instead.
    """
    if not native_session.valid(session) or sessionfeed.subscriptions(session).tasks:
        return None
    slug = task_here(root)
    if slug is None:
        door = f'python -m dev_lab.dev.forgefeed subscribe --session {session} task:<slug>'
        return f'{RULE}: session {session} hears no task and {root} works on none -- DEAF-TO-ITS-TASK; door: {door}'
    sessionfeed.subscribe(session, tasks=(slug,))
    return f'{RULE}: session {session} heard no task; subscribed it to task:{slug} (the task {root} works on)'


def forum_here(root: Path) -> tuple[str, ...]:
    """The forum threads *root*'s checkout declares (:mod:`dev_lab.dev.forumthreads`); a bad declaration is said."""
    try:
        return forumthreads.declared(root)
    except ValueError as refused:
        emit(f'{RULE}: the forum is unheard -- {refused}; door: fix the declaration in the repo pyproject')
    except (OSError, subprocess.CalledProcessError) as failed:
        emit(f'{RULE}: the forum is unheard -- its origin is unreadable ({failed}); door: git remote -v')
    return ()


def inbox_hook(stdin: TextIO) -> None:
    """The UserPromptSubmit hook: this session's unread events, once; its branch's task is subscribed on the way."""
    payload = hook_payload(stdin)
    session = str(payload.get('session_id') or '')
    lines: list[str] = []
    slug = task_here(Path(str(payload.get('cwd') or Path.cwd()))) if native_session.valid(session) else None
    if slug is not None and slug not in sessionfeed.subscriptions(session).tasks:
        lines += _forgefeed_inbox.take_task_unread(session, slug)  # heard before it subscribed
        sessionfeed.subscribe(session, tasks=(slug,))
    lines += _forgefeed_inbox.take_unread(session)
    if native_session.valid(session):
        lines += forgewaves.news(session)
    told = [f"{RULE}: news on this session's task:\n" + '\n'.join(dict.fromkeys(lines))] if lines else []
    if died := _forgefeed_death.death():  # every-wall-teaches: the hearer's unplanned death is said, never silence
        told.insert(0, died)
    if said := '\n'.join(told):
        emit(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': said}}))


def running_session() -> str:
    """The native id of the harness session this process runs in; ``''`` outside one or when ambiguous."""
    try:
        return native_session.session_of()
    except ValueError:
        return ''


def reader(key: str) -> Callable[[str | None], Sequence[IssueComment]]:
    """How thread *key* (``<host>/<owner>/<repo>#<n>``) is read: its comments created at or after a time."""
    where, number = key.rsplit('#', 1)
    host, owner, repo = where.split('/', 2)
    client = clients_at(Path.cwd())(Forge(host, owner, repo))
    return lambda since: issue_comments(client, int(number), since=since)


def names_of(session: str) -> tuple[str, ...]:
    """What *session* answers to: its subscribed tasks and the seats the ledger gives them."""
    tasks = sessionfeed.subscriptions(session).tasks
    seats = _forgefeed_hear.ledger_seats()
    return tuple(sorted({*tasks, *(seats[t] for t in tasks if t in seats)}))


def _comments(session: str, key: str) -> list[str]:
    """*session*'s unread comments on *key*, said; a failed read is said with its cause and door."""
    try:
        return sessionreceipt.unread(session, key, reader(key), names=names_of(session))
    except (ForgeCallFailed, OSError, ValueError) as failed:
        where, number = key.rsplit('#', 1)
        door = f'python -m dev_lab.dev.forge issue view {number} in a checkout of {where}'
        return [f'  (its comments were not read: {failed}; read them: {door})']


def unread(session: str, key: str) -> list[str]:
    """The comments on thread *key* *session* has not read, its receipt moved; never nothing (v1 #705).

    Server mail is no forge thread: its event line is the whole message, so nothing is read behind it.
    """
    if key == _forgefeed_hear.SERVER_THREAD:
        return []
    return _comments(session, key) or [sessionreceipt.nothing_new(session, key)]


def catch_up(session: str) -> list[str]:
    """Every comment newer than *session*'s receipt on each thread it holds one on or subscribes to, said.

    Comments that landed while no await ran, or whose change event the hearer did not route to it, are not lost.
    """
    lines: list[str] = []
    for key in sorted({*sessionreceipt.keys(session), *sessionfeed.subscriptions(session).threads}):
        if said := _comments(session, key):
            lines += [f'{key} comments since your last read:', *said]
    return lines


SUBSCRIBE_FORM: Final = 'subscribe [--session <id>] task:<slug>|<forge>/<owner>/<repo>#<n> ...'


def subscribe(args: list[str]) -> int:
    """``subscribe [--session <id>] task:<slug>|<forge>#<n> ...``: what this session hears, by name."""
    named = args[:1] == ['--session'] and len(args) > 1
    session, words = (args[1], args[2:]) if named else (running_session(), args)
    try:
        tasks, threads = sessionfeed.parse(words)
    except ValueError as refused:
        emit(f'{RULE}: {refused}. Door: python -m dev_lab.dev.forgefeed {SUBSCRIBE_FORM}', err=True)
        return 2
    if not session or not words:
        emit(f'{RULE}: no session to subscribe; run inside a harness or pass --session <native id>', err=True)
        return 1
    held = sessionfeed.subscribe(session, tasks=tasks, threads=threads)
    emit(f'{session} hears tasks {sorted(held.tasks)} and threads {sorted(held.threads)}')
    return 0

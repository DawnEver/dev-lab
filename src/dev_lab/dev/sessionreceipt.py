"""READ RECEIPTS (D314): the newest comment each session has read on each thread, and what it has not read yet.

``forgefeed await`` wakes a session on a changed thread; the event says only that it changed. :func:`unread` reads
the thread's comments since the session's receipt for it, says each one and moves the receipt to the newest, so a
comment is said to a session once, and a comment the session itself posted through the comment door is never said
to it (:func:`dev_lab.dev.forgethreads.own_comments`: every seat posts as one login, so only the door can tell whose
words they are). A comment naming one of the session's NAMES (its tasks and their seats, as a whole
word: ``**G-toolchain:**``, ``-> toolchain``) is said WHOLE; any other says its id, author, first lines and the door
that reads it whole (v1 #705: asks cut to three lines went unseen for hours). A change with no new comment is said as
such, with the door to the thread (:func:`nothing_new`), never as a bare "changed at".
The receipt lives under the hearer's directory,
``<home>/forgefeed/receipts/<session>.json``: ``{thread key: {"id": newest comment id, "at": its created time}}``.
Without a receipt the session has read nothing on the thread since it subscribed (:mod:`dev_lab.dev.sessionfeed`).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import TYPE_CHECKING, Final, cast

from lab_commons.compute.durable import durable_text

from dev_lab.dev import sessionfeed
from dev_lab.dev.forgethreads import feed_dir, own_comments

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_lab.dev.forgeissue import IssueComment

__all__ = ['FIRST_LINES', 'addressed', 'keys', 'nothing_new', 'receipt', 'unread']

#: How many lines of a comment not addressed to the session are said; the rest is counted, with its door.
FIRST_LINES: Final = 3


def _path(session: str) -> Path:
    return feed_dir() / 'receipts' / f'{session}.json'


def _receipts(session: str) -> dict[str, object]:
    try:
        found: object = json.loads(_path(session).read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    return cast('dict[str, object]', found) if isinstance(found, dict) else {}


def receipt(session: str, key: str) -> tuple[int, str]:
    """``(id, created)`` of the newest comment *session* has read on thread *key*; ``(0, '')`` when none."""
    held = _receipts(session).get(key)
    row = cast('dict[str, object]', held) if isinstance(held, dict) else {}
    found = row.get('id')
    return (found if isinstance(found, int) else 0), str(row.get('at') or '')


def keys(session: str) -> tuple[str, ...]:
    """Every thread *session* holds a receipt on."""
    return tuple(sorted(_receipts(session)))


def addressed(body: str, names: Sequence[str]) -> bool:
    """Whether *body* names any of *names* as a whole word, whatever its case."""
    return any(re.search(rf'(?<!\w){re.escape(name)}(?!\w)', body, re.IGNORECASE) for name in names if name)


def _where(key: str) -> tuple[str, str]:
    where, number = key.rsplit('#', 1)
    return where, number


def _said(key: str, comment: IssueComment, names: Sequence[str]) -> str:
    lines = comment.body.splitlines() or ['']
    head = f'  comment {comment.id} {comment.author} {comment.created}: {lines[0]}'
    if addressed(comment.body, names):
        return '\n'.join([head + '  [names you: said whole]', *(f'    {x}' for x in lines[1:])])
    rest = len(lines) - FIRST_LINES
    door = f'python -m dev_lab.dev.forge issue comment-view {comment.id} in a checkout of {_where(key)[0]}'
    more = [f'    (+{rest} more lines; read it whole: {door})'] if rest > 0 else []
    return '\n'.join([head, *(f'    {x}' for x in lines[1:FIRST_LINES]), *more])


def nothing_new(session: str, key: str) -> str:
    """The line for a change on *key* that brought *session* no comment: what it was not, and the door to see it."""
    newest, _at = receipt(session, key)
    where, number = _where(key)
    after = f'comment {newest}' if newest else 'your subscription'
    door = f'python -m dev_lab.dev.forge issue view {number} in a checkout of {where}'
    return f'  (no new comment since {after}: the change is a label, edit, push or state; see it: {door})'


def unread(
    session: str, key: str, read: Callable[[str | None], Sequence[IssueComment]], *, names: Sequence[str] = ()
) -> list[str]:
    """Each comment on thread *key* newer than *session*'s receipt, said; the receipt moves to the newest.

    *read* lists the thread's comments created at or after its argument (``None``: all of them); a comment naming
    one of *names* is said whole. A comment *session* posted moves the receipt but is never said.
    """
    newest, at = receipt(session, key)
    if not at and (since := sessionfeed.subscriptions(session).since):
        at = dt.datetime.fromtimestamp(since, dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    fresh = sorted((one for one in read(at or None) if one.id > newest), key=lambda one: one.id)
    if fresh:
        held = _receipts(session)
        held[key] = {'id': fresh[-1].id, 'at': fresh[-1].created}
        _path(session).parent.mkdir(parents=True, exist_ok=True)
        durable_text(_path(session), json.dumps(held))
    mine = own_comments(session, key)
    return [_said(key, one, names) for one in fresh if one.id not in mine]


# ORIGINAL: 2026-11-30, read receipts: the newest comment each session read (D314)
__provenance__ = ('original',)

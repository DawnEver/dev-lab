"""READ RECEIPTS (D314): the newest comment each session has read on each thread, and what it has not read yet.

``forgefeed await`` wakes a session on a changed thread; the event says only that it changed. :func:`unread` reads
the thread's comments since the session's receipt for it, says each one (author, time, its first lines) and moves the
receipt to the newest, so a comment is said to a session once. The receipt lives under the hearer's directory,
``<home>/forgefeed/receipts/<session>.json``: ``{thread key: {"id": newest comment id, "at": its created time}}``.
Without a receipt the session has read nothing on the thread since it subscribed (:mod:`dev_lab.dev.sessionfeed`).
"""

from __future__ import annotations

import datetime as dt
import json
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev import sessionfeed
from dev_lab.dev.forgethreads import feed_dir

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_lab.dev.forgeissue import IssueComment

__all__ = ['FIRST_LINES', 'receipt', 'unread']

#: How many lines of each comment body are said; the rest is counted.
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


def _said(comment: IssueComment) -> str:
    lines = comment.body.splitlines() or ['']
    rest = len(lines) - FIRST_LINES
    more = [f'    (+{rest} more lines)'] if rest > 0 else []
    return '\n'.join(
        [f'  {comment.author} {comment.created}: {lines[0]}', *(f'    {x}' for x in lines[1:FIRST_LINES]), *more]
    )


def unread(session: str, key: str, read: Callable[[str | None], Sequence[IssueComment]]) -> list[str]:
    """Each comment on thread *key* newer than *session*'s receipt, said; the receipt moves to the newest.

    *read* lists the thread's comments created at or after its argument (``None``: all of them).
    """
    newest, at = receipt(session, key)
    if not at and (since := sessionfeed.subscriptions(session).since):
        at = dt.datetime.fromtimestamp(since, dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    fresh = sorted((one for one in read(at or None) if one.id > newest), key=lambda one: one.id)
    if fresh:
        held = _receipts(session)
        held[key] = {'id': fresh[-1].id, 'at': fresh[-1].created}
        _path(session).parent.mkdir(parents=True, exist_ok=True)
        _path(session).write_text(json.dumps(held), encoding='utf-8')
    return [_said(one) for one in fresh]


# ORIGINAL: 2026-11-30, read receipts: the newest comment each session read (D314)
__provenance__ = ('original',)

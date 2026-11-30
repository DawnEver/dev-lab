"""THE THREADS A TASK HEARS: one ``issues?since=`` read per repository, its cursor, and this machine's own comments.

Split from :mod:`dev_lab.dev.forgefeed` (module-size band) so the one comment door
(:class:`dev_lab.dev.forgework.Client`) can record its own comments without importing the hearer.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import time
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons import home as _home
from lab_commons.config import section
from lab_commons.quantity import Renamed, parse, refuse_renamed

from dev_lab.dev import native_session

if TYPE_CHECKING:
    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = [
    'LABEL',
    'OWN_WINDOW_S',
    'PAGE',
    'Thread',
    'cursor',
    'declared_seconds',
    'feed_dir',
    'has_content',
    'is_own',
    'own',
    'read_feed',
    'read_json',
    'record_own',
    'route',
]

#: The label prefix that subscribes a thread to a task: ``task:<slug>``.
LABEL: Final = 'task:'
#: Issues per page; a shorter page is the last.
PAGE: Final = 50


def feed_dir() -> Path:
    """The hearer's directory under the machine home: lock, beat, cursors, task queues, own comments."""
    return _home.home() / 'forgefeed'


def read_json(path: Path) -> dict[str, object]:
    """*path*'s JSON object, or ``{}`` when it is missing, unreadable or not an object."""
    try:
        found = json.loads(path.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    return cast('dict[str, object]', found) if isinstance(found, dict) else {}


@dataclasses.dataclass(frozen=True)
class Thread:
    """One changed issue or PR: its repository, number, kind, title, when it last changed, and its labels."""

    forge: Forge
    number: int
    kind: str
    title: str
    updated: str
    labels: tuple[str, ...] = ()
    comments: int = 0
    state: str = ''

    @property
    def key(self) -> str:
        """``<host>/<owner>/<repo>#<number>``: the same key :mod:`dev_lab.dev.sessionprs` gives a PR."""
        return f'{self.forge.identity}#{self.number}'


def _thread(forge: Forge, raw: dict[str, object]) -> Thread | None:
    """One issue or PR of *forge* from its ``issues`` listing row, labels inline."""
    number = raw.get('number')
    if not isinstance(number, int):
        return None
    kind = 'pull' if raw.get('pull_request') else 'issue'
    listed = raw.get('labels')
    names = cast('list[object]', listed) if isinstance(listed, list) else []
    labels = tuple(str(cast('dict[str, object]', one).get('name') or '') for one in names if isinstance(one, dict))
    comments = raw.get('comments')
    count = comments if isinstance(comments, int) else 0
    title, updated = str(raw.get('title') or ''), str(raw.get('updated_at') or '')
    return Thread(forge, number, kind, title, updated, labels, count, str(raw.get('state') or ''))


def has_content(thread: Thread) -> bool:
    """Whether *thread* brings news since it was last heard: a comment beyond the count seen, or a state change.

    The listing row's ``comments`` count and ``state`` are the content; an edit, a label change or any other bare
    ``updated_at`` bump is not (a subscribed thread woke its session every few minutes on edits, 2026-11-30). A thread
    never seen before is news. The fingerprint is kept per thread under :func:`feed_dir`.
    """
    path = feed_dir() / 'thread-content.json'
    seen = cast('dict[str, object]', read_json(path))
    held = seen.get(thread.key)
    pair = cast('list[object]', held) if isinstance(held, list) else []
    count = pair[0] if len(pair) == len(('count', 'state')) and isinstance(pair[0], int) else -1
    state = pair[1] if len(pair) == len(('count', 'state')) else None
    new = thread.comments > count or thread.state != state
    if new:
        seen[thread.key] = [max(thread.comments, count), thread.state]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(seen), encoding='utf-8')
    return new


def _cursor_path(forge: Forge) -> Path:
    return feed_dir() / 'cursor' / forge.host / forge.owner / f'{forge.repo}.json'


def cursor(forge: Forge) -> str:
    """The cursor of *forge*'s repository: the newest ``updated_at`` already heard, ``''`` before the first read."""
    return str(read_json(_cursor_path(forge)).get('since') or '')


def _etag(forge: Forge) -> str:
    return str(read_json(_cursor_path(forge)).get('etag') or '')


def read_feed(client: Client) -> list[Thread]:
    """ONE read (more only while pages are full): *client*'s repository's issues and PRs updated since its cursor.

    The cursor moves to the newest ``updated_at`` seen; a thread exactly at the cursor is not heard twice.
    """
    forge = client.forge
    since, etag = cursor(forge), _etag(forge)
    threads: list[Thread] = []
    page, new_etag = 1, etag
    while True:
        query = f'?state=all&limit={PAGE}&per_page={PAGE}&page={page}' + (f'&since={since}' if since else '')
        status, header, found = client.call_conditional(
            'GET', f'{client.repo}/issues{query}', etag if page == 1 else ''
        )
        if status == HTTPStatus.NOT_MODIFIED:
            return []
        if page == 1 and header:
            new_etag = header
        rows = cast('list[object]', found) if isinstance(found, list) else []
        dicts = [cast('dict[str, object]', raw) for raw in rows if isinstance(raw, dict)]
        threads += [t for raw in dicts if (t := _thread(forge, raw)) is not None and t.updated != since]
        if len(rows) < PAGE:
            break
        page += 1
    newest = max([since, *(t.updated for t in threads)])
    if newest != since or new_etag != etag:
        _cursor_path(forge).parent.mkdir(parents=True, exist_ok=True)
        _cursor_path(forge).write_text(json.dumps({'since': newest, 'etag': new_etag}), encoding='utf-8')
    return threads


#: A thread changed within this many seconds of a session's own comment on it is that comment: no news to THAT session.
OWN_WINDOW_S: Final = 5.0


def _own_path() -> Path:
    return feed_dir() / 'own-comments.jsonl'


def _posting_session() -> str:
    """The native id of the harness session posting; ``''`` outside one or when ambiguous."""
    try:
        return native_session.session_of()
    except ValueError:
        return ''


def record_own(key: str, at: float | None = None, *, session: str | None = None) -> None:
    """Remember that *session* (the running one by default) commented on thread *key* at *at* (the comment door).

    Per SESSION, not per machine: several sessions on one workstation coordinate through the forge, so one's
    comment is news to every other session listening to the thread.
    """
    who = _posting_session() if session is None else session
    _own_path().parent.mkdir(parents=True, exist_ok=True)
    with _own_path().open('a', encoding='utf-8') as out:
        out.write(json.dumps({'key': key, 'at': time.time() if at is None else at, 'session': who}) + '\n')


def own() -> dict[str, list[tuple[float, str]]]:
    """Thread key -> ``(time, posting session)`` of each own comment on it (:func:`record_own`)."""
    found: dict[str, list[tuple[float, str]]] = {}
    try:
        lines = _own_path().read_text(encoding='utf-8').splitlines()
    except OSError:
        return found
    for raw in lines:
        with contextlib.suppress(ValueError, KeyError, TypeError):
            row = json.loads(raw)
            found.setdefault(str(row['key']), []).append((float(row['at']), str(row['session'])))
    return found


def is_own(thread: Thread, own: dict[str, list[tuple[float, str]]], session: str) -> bool:
    """Whether *thread*'s newest change is *session*'s own comment: within :data:`OWN_WINDOW_S` of one it posted."""
    stamps = own.get(thread.key)
    if not stamps or not thread.updated:
        return False
    try:
        changed = dt.datetime.fromisoformat(thread.updated).timestamp()
    except ValueError:
        return False
    return any(who == session and abs(changed - at) <= OWN_WINDOW_S for at, who in stamps)


def route(thread: Thread, labels: tuple[str, ...], pr_tasks: dict[str, set[str]]) -> set[str]:
    """The tasks *thread* belongs to: its ``task:<slug>`` labels and the tasks whose sessions opened it."""
    named = {label[len(LABEL) :] for label in labels if label.startswith(LABEL) and len(label) > len(LABEL)}
    return named | pr_tasks.get(thread.key, set())


#: ``[forgefeed]`` keys retired by the 2026-11-25 ruling (the value carries its unit), refused with their new line.
FEED_RENAMED: Final = {'tick_s': Renamed('tick', 's'), 'prune_duty_s': Renamed('prune_duty', 's')}


def declared_seconds(table_name: str, key: str, default: float, table: object = None) -> float:
    """``[<table_name>] <key>`` of the machine file (or *table*): a positive duration, in seconds, else *default*.

    Read through :func:`lab_commons.quantity.parse` (``tick = "2 min"``); a retired ``<key>_s`` is refused with its
    new line (:data:`FEED_RENAMED`).

    Raises:
        ValueError: the declared value is not a positive duration, or is a retired key (named, with its key).

    """
    if table is None:
        table = section(table_name)
    held = table if isinstance(table, dict) else {}
    refuse_renamed(f'[{table_name}]', held, FEED_RENAMED)
    if key not in held:
        return float(default)
    return parse(f'[{table_name}] {key}', held[key], 'duration', positive=True)

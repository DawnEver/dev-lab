"""THE THREADS A TASK HEARS: one ``issues?since=`` read per repository, its cursor, and this machine's own comments.

Split from :mod:`dev_lab.dev.forgefeed` (module-size band) so the one comment door
(:class:`dev_lab.dev.forgework.Client`) can record its own comments without importing the hearer.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import re
import time
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons import home as _home
from lab_commons.config import section
from lab_commons.quantity import Renamed, parse, refuse_renamed

from dev_lab.dev import native_session

if TYPE_CHECKING:
    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = [
    'LABEL',
    'OWNER',
    'OWNER_LABEL',
    'OWN_WINDOW_S',
    'PAGE',
    'Thread',
    'cursor',
    'declared_seconds',
    'feed_dir',
    'is_own',
    'own',
    'own_comments',
    'read_feed',
    'read_json',
    'record_own',
    'route',
]

#: The label prefix that subscribes a thread to a task: ``task:<slug>``.
LABEL: Final = 'task:'
#: The role an issue names as its owner -- ``(owner <role>, ...)`` in its title or an ``owner: <role>`` body line
#: (v1 #13's owner table) -- routes it to the task of that name, whose sessions hear it without a subscribe.
OWNER: Final = re.compile(r'\(owner\s+([A-Za-z0-9][\w.-]*)|^[ \t]*owner:[ \t]*([A-Za-z0-9][\w.-]*)', re.MULTILINE)
#: The label naming a task issue's owner seat, ``owner:<seat>`` (:mod:`dev_lab.dev.taskissue`); it routes the issue
#: before any title or body :data:`OWNER` does, so a task issue reaches its seat without a manual binding.
OWNER_LABEL: Final = 'owner:'
#: Issues per page; a shorter page is the last.
PAGE: Final = 50


def feed_dir() -> Path:
    """The hearer's directory under the machine home: lock, beat, cursors, task queues, own comments."""
    return _home.home() / 'forgefeed'


def read_json(path: Path) -> dict[str, Any]:
    """*path*'s JSON object, or ``{}`` when it is missing, unreadable or not an object."""
    try:
        found = json.loads(path.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    return cast('dict[str, Any]', found) if isinstance(found, dict) else {}


@dataclasses.dataclass(frozen=True)
class Thread:
    """One changed issue or PR: its repository, number, kind, title, when it last changed, labels, owner role.

    *comments* is its comment count now (``-1`` when the forge gave none); *seen* the ``(count, updated)`` the
    hearer last heard it at (``(-1, '')`` before), so a session's own comment hides only itself (:func:`is_own`).
    """

    forge: Forge
    number: int
    kind: str
    title: str
    updated: str
    labels: tuple[str, ...] = ()
    owner: str = ''
    comments: int = -1
    seen: tuple[int, str] = (-1, '')

    @property
    def key(self) -> str:
        """``<host>/<owner>/<repo>#<number>``: the same key :mod:`dev_lab.dev.sessionprs` gives a PR."""
        return f'{self.forge.identity}#{self.number}'


def _thread(forge: Forge, raw: dict) -> Thread | None:
    """One issue or PR of *forge* from its ``issues`` listing row, labels inline."""
    row = cast('dict[str, object]', raw)
    number = row.get('number')
    if not isinstance(number, int):
        return None
    kind = 'pull' if row.get('pull_request') else 'issue'
    labels = tuple(str(one.get('name') or '') for one in raw.get('labels') or () if isinstance(one, dict))
    title = str(row.get('title') or '')
    labeled = next((one[len(OWNER_LABEL) :].lower() for one in labels if one.startswith(OWNER_LABEL)), '')
    owner = labeled or _owner(title) or _owner(str(row.get('body') or ''))
    count = row.get('comments')
    comments = count if isinstance(count, int) else -1
    return Thread(forge, number, kind, title, str(row.get('updated_at') or ''), labels, owner, comments)


def _owner(text: str) -> str:
    """The owner role *text* names (:data:`OWNER`), lowercased as a task slug; ``''`` when it names none."""
    found = OWNER.search(text)
    return next(group for group in found.groups() if group).lower() if found else ''


def _cursor_path(forge: Forge) -> Path:
    return feed_dir() / 'cursor' / forge.host / forge.owner / f'{forge.repo}.json'


def cursor(forge: Forge) -> str:
    """The cursor of *forge*'s repository: the newest ``updated_at`` already heard, ``''`` before the first read."""
    return str(read_json(_cursor_path(forge)).get('since') or '')


def read_feed(client: Client) -> list[Thread]:
    """ONE read (more only while pages are full): *client*'s repository's issues and PRs updated since its cursor.

    The cursor moves to the newest ``updated_at`` seen. The forge's ``since`` is inclusive and its clock has whole
    seconds, so a thread is deduplicated by its IDENTITY at the cursor second (``at_cursor``), never by the time
    alone: another thread changed in that same second after the read is still heard (v1 #1285). Each thread's
    ``(comment count, updated)`` is kept (``seen``) for :func:`is_own`.
    """
    forge = client.forge
    held = read_json(_cursor_path(forge))
    since, etag = str(held.get('since') or ''), str(held.get('etag') or '')
    kept = held.get('at_cursor')
    at_cursor = {n for n in cast('list[object]', kept) if isinstance(n, int)} if isinstance(kept, list) else set[int]()
    prior = held.get('seen')
    seen: dict[str, object] = dict(cast('dict[str, object]', prior)) if isinstance(prior, dict) else {}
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
        rows = cast('list[dict[str, Any]]', found) if isinstance(found, list) else []
        listed = [t for raw in rows if (t := _thread(forge, raw)) is not None]
        threads += [t for t in listed if not (t.updated == since and t.number in at_cursor)]
        if len(rows) < PAGE:
            break
        page += 1
    newest = max([since, *(t.updated for t in threads)])
    at_newest = {t.number for t in threads if t.updated == newest} | (at_cursor if newest == since else set[int]())
    heard = [dataclasses.replace(t, seen=_seen(seen.get(str(t.number)))) for t in threads]
    seen |= {str(t.number): [t.comments, t.updated] for t in threads}
    if threads or new_etag != etag:
        body = {'since': newest, 'etag': new_etag, 'at_cursor': sorted(at_newest), 'seen': seen}
        _cursor_path(forge).parent.mkdir(parents=True, exist_ok=True)
        _cursor_path(forge).write_text(json.dumps(body), encoding='utf-8')
    return heard


def _seen(row: object) -> tuple[int, str]:
    """A kept ``[count, updated]`` as :attr:`Thread.seen`; ``(-1, '')`` when none or unreadable."""
    match row:
        case [int(count), updated]:
            return count, str(updated)
        case _:
            return -1, ''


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


def record_own(key: str, at: float | None = None, *, session: str | None = None, comment: int = 0) -> None:
    """Remember that *session* (the running one by default) posted comment *comment* on thread *key* at *at*.

    The comment door calls it. Per SESSION, not per machine: every seat posts as one forge login and several
    sessions on one workstation coordinate through the forge, so one's comment is news to every other session
    listening to the thread -- and, by its id, never to the one that posted it (:func:`own_comments`). A post
    outside a session records nothing.
    """
    who = _posting_session() if session is None else session
    if not who:
        return
    row = {'key': key, 'at': time.time() if at is None else at, 'session': who, 'comment': comment}
    _own_path().parent.mkdir(parents=True, exist_ok=True)
    with _own_path().open('a', encoding='utf-8') as out:
        out.write(json.dumps(row) + '\n')


def _own_rows() -> list[dict[str, Any]]:
    try:
        lines = _own_path().read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    found: list[dict[str, Any]] = []
    for raw in lines:
        with contextlib.suppress(ValueError):
            row = json.loads(raw)
            found += [row] if isinstance(row, dict) else []
    return found


def own() -> dict[str, list[tuple[float, str]]]:
    """Thread key -> ``(time, posting session)`` of each own comment on it (:func:`record_own`)."""
    found: dict[str, list[tuple[float, str]]] = {}
    for row in _own_rows():
        with contextlib.suppress(ValueError, KeyError, TypeError):
            found.setdefault(str(row['key']), []).append((float(row['at']), str(row['session'])))
    return found


def own_comments(session: str, key: str) -> frozenset[int]:
    """The ids of the comments *session* posted on thread *key* through the comment door (:func:`record_own`)."""
    rows = (row for row in _own_rows() if row.get('session') == session and row.get('key') == key)
    return frozenset(found for row in rows if isinstance(found := row.get('comment'), int) and found)


def _stamp(text: str) -> float | None:
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def is_own(thread: Thread, own: dict[str, list[tuple[float, str]]], session: str) -> bool:
    """Whether *thread*'s change is ONLY *session*'s own comments, so no news to it.

    Its newest change is within :data:`OWN_WINDOW_S` of a comment *session* posted and -- where the hearer heard the
    thread before -- it gained no more comments than *session* posted since then: a peer's comment earlier in the
    same tick is still news (v1 #1285).
    """
    stamps = [at for at, who in own.get(thread.key, ()) if who == session]
    changed = _stamp(thread.updated) if thread.updated else None
    if changed is None or not any(abs(changed - at) <= OWN_WINDOW_S for at in stamps):
        return False
    count, updated = thread.seen
    if count < 0 or thread.comments < 0:
        return True
    before = _stamp(updated) if updated else None
    mine = sum(1 for at in stamps if before is None or at > before + OWN_WINDOW_S)
    return thread.comments - count <= mine


def route(thread: Thread, labels: tuple[str, ...], pr_tasks: dict[str, set[str]]) -> set[str]:
    """The tasks *thread* belongs to: its ``task:<slug>`` labels, its owner role, the tasks whose sessions opened it."""
    named = {label[len(LABEL) :] for label in labels if label.startswith(LABEL) and len(label) > len(LABEL)}
    owned: set[str] = {thread.owner} if thread.owner else set()
    return named | owned | pr_tasks.get(thread.key, set())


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


# the threads read, cursor and own comments, split from forgefeed (module-size band)
__provenance__ = ('original',)

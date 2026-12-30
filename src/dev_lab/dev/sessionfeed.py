"""WHAT EACH SESSION HEARS (D319): its subscription, independent of the branch its checkout is on.

:mod:`dev_lab.dev.forgefeed` routes every changed thread to the sessions that listen to it; this module holds who
listens to what:

* A SUBSCRIPTION IS PER SESSION. ``<home>/sessions/<session>.subs`` (JSON) names the tasks (``task:<slug>``) and the
  thread keys (``<forge>#<n>``, e.g. a coordination issue addressed to the session's role) the session hears. A
  session on ``main``, ``integrate/main`` or a review worktree subscribes as well as one on ``pr/<slug>/<x>``; the
  first prompt subscribes a session to the task its checkout's branch names.
* A PR THE SESSION AUTHORED is heard without subscribing (:mod:`dev_lab.dev.sessionprs`).
* ONE QUEUE PER SESSION. Each event lands in the session's inbox (:func:`dev_lab.dev._forgefeed_inbox.deliver`),
  the one harness-neutral delivery queue its prompt hook and its wake adapter read (:mod:`dev_lab.dev.sessionwake`).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons import home as _home

from dev_lab.dev import _forgefeed_inbox, native_session, sessionprs
from dev_lab.dev.forgethreads import LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ['SUFFIX', 'Subs', 'listeners', 'parse', 'subscribe', 'subscribers', 'subscriptions']

#: The parts of a thread key's place, before its ``#<n>``: the reader resolves the forge from all three.
_PLACE: Final = ('forge', 'owner', 'repo')
#: The file suffix of a session's subscription, beside its PR record.
SUFFIX: Final = '.subs'


@dataclass(frozen=True)
class Subs:
    """What one session hears: tasks by slug, threads by key, since when (epoch seconds; 0 when never).

    *seats* are the names it sent mail under: the seats it IS, where its tasks only say which it follows.
    """

    tasks: frozenset[str] = frozenset()
    threads: frozenset[str] = frozenset()
    since: float = 0.0
    seats: frozenset[str] = frozenset()


def _path(session: str) -> Path:
    if not native_session.valid(session):
        msg = f'{session!r} is not a native session id.\nDoor: subscribe from inside a harness, or pass --session <id>.'
        raise ValueError(msg)
    return _home.home() / native_session.SESSIONS / f'{session}{SUFFIX}'


def subscriptions(session: str) -> Subs:
    """*session*'s subscription; empty when it has none. A held thread key :func:`parse` refuses is not read."""
    try:
        raw = json.loads(_path(session).read_text(encoding='utf-8'))
        threads = frozenset(key for key in raw['threads'] if _thread(key))  # one held before parse refused it
        return Subs(frozenset(raw['tasks']), threads, float(raw['since']), frozenset(raw.get('seats', ())))
    except OSError, ValueError, KeyError, TypeError:
        return Subs()


def subscribe(
    session: str,
    *,
    tasks: Iterable[str] = (),
    threads: Iterable[str] = (),
    seats: Iterable[str] = (),
    at: float | None = None,
) -> Subs:
    """Add *tasks*, *threads* and own *seats* to *session*'s subscription; the first one stamps ``since``."""
    held = subscriptions(session)
    new = Subs(
        held.tasks | frozenset(tasks),
        held.threads | frozenset(threads),
        held.since or (time.time() if at is None else at),
        held.seats | frozenset(seats),
    )
    if new != held:
        path = _path(session)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {
            'tasks': sorted(new.tasks),
            'threads': sorted(new.threads),
            'since': new.since,
            'seats': sorted(new.seats),
        }
        path.write_text(json.dumps(body), encoding='utf-8')
    return new


def _thread(word: str) -> bool:
    """Whether *word* is a thread key: ``<forge>/<owner>/<repo>#<n>``, each part present."""
    where, _, number = word.rpartition('#')
    return number.isdigit() and len(parts := where.split('/')) == len(_PLACE) and all(parts)


def parse(words: Iterable[str]) -> tuple[list[str], list[str]]:
    """``(tasks, threads)`` named by *words*: ``task:<slug>`` or ``<forge>/<owner>/<repo>#<n>``.

    A thread key needs all three parts of its place: the reader resolves the forge from them, so a key missing one
    (``<owner>/<repo>#<n>``) would be held and then fail every read.

    Raises:
        ValueError: a word is neither (named, with the two shapes).

    """
    tasks: list[str] = []
    threads: list[str] = []
    for word in words:
        if word.startswith(LABEL) and len(word) > len(LABEL):
            tasks.append(word[len(LABEL) :])
        elif _thread(word):
            threads.append(word)
        else:
            msg = f'{word!r} is no subscription; name task:<slug> or <forge>/<owner>/<repo>#<n>'
            raise ValueError(msg)
    return tasks, threads


def subscribers() -> dict[str, Subs]:
    """Every session on this machine with a subscription."""
    found = _home.home() / native_session.SESSIONS
    if not found.is_dir():
        return {}
    names = (p.name[: -len(SUFFIX)] for p in found.glob(f'*{SUFFIX}'))
    return {name: subscriptions(name) for name in sorted(names) if native_session.valid(name)}


def _authors() -> dict[str, set[str]]:
    """PR key -> the sessions that opened it, for every open PR a session here recorded."""
    found: dict[str, set[str]] = {}
    for session in _forgefeed_inbox.sessions():
        for row in sessionprs.open_rows(session):
            found.setdefault(row.key, set()).add(session)
    return found


def listeners(key: str, tasks: set[str], subs: dict[str, Subs] | None = None) -> set[str]:
    """The sessions that hear thread *key* routed to *tasks*: by task, by thread key, or as its PR's author."""
    held = subscribers() if subs is None else subs
    heard = {s for s, sub in held.items() if sub.tasks & tasks or key in sub.threads}
    return heard | _authors().get(key, set())


# ORIGINAL: what each session hears -- tasks, threads, its PRs -- whatever its branch (D319)
__provenance__ = ('original',)

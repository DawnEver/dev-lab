"""A repo's FORUM: the threads every session working in it must hear, declared by the repo, heard without a task.

A label routes a thread to the sessions bound to its task; an all-seats thread (a queue, a coordination issue) must
reach every session in the repo whatever it is bound to. The repo declares those in its own pyproject::

    [tool.dev_lab.forum]
    threads = [1, 10, 13]

:func:`declared` keys each by the checkout's origin (``<host>/<owner>/<repo>#<n>``); the SessionStart hook
(:mod:`dev_lab.dev.forgefeed`) subscribes the session to them, and :func:`unheard` says, each with its door, what
still keeps one from reaching it: the hearer down, stale or not ticking, or the repository no hearer reads.
"""

from __future__ import annotations

import json
import tomllib
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev import sessionfeed
from dev_lab.dev.family import declared_table
from dev_lab.dev.forge import forge_from_remote
from dev_lab.dev.forgefeedstatus import beat_path, hearer_faults
from dev_lab.dev.gitdirs import checkout_of

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__all__ = ['TABLE', 'declared', 'unheard']

#: The ``[tool.dev_lab.<TABLE>]`` a repo declares its forum in.
TABLE: Final = 'forum'
_WHERE: Final = f'[tool.dev_lab.{TABLE}] threads'


def declared(path: Path) -> tuple[str, ...]:
    """The forum thread keys the checkout holding *path* declares; ``()`` outside a checkout or without a forum.

    Raises:
        ValueError: ``threads`` is not a list of positive issue numbers (named, with its shape).

    """
    root = checkout_of(path)
    if root is None or not (manifest := root / 'pyproject.toml').is_file():
        return ()
    numbers = declared_table(tomllib.loads(manifest.read_text(encoding='utf-8')), TABLE, {}).get('threads', [])
    if not isinstance(numbers, list) or not all(isinstance(n, int) and n > 0 for n in cast('list[object]', numbers)):
        msg = f'{_WHERE} must be a list of issue numbers, e.g. threads = [1, 13]; got {numbers!r}'
        raise ValueError(msg)
    if not numbers:
        return ()
    identity = forge_from_remote(root).identity
    return tuple(f'{identity}#{n}' for n in cast('list[int]', numbers))


def unheard(session: str, keys: Sequence[str], *, now: float) -> list[tuple[str, str]]:
    """Why *session* would not hear the forum *keys*, each with its door; ``[]`` when it hears them all."""
    if not keys:
        return []
    found = hearer_faults(now)
    missing = sorted(set(keys) - sessionfeed.subscriptions(session).threads)
    if missing:
        door = f'python -m dev_lab.dev.forgefeed subscribe --session {session} {" ".join(missing)}'
        found.append((f'not subscribed to {", ".join(missing)}', door))
    try:
        beat: object = json.loads(beat_path().read_text(encoding='utf-8'))
    except OSError, ValueError:
        beat = {}
    hosts = cast('dict[str, object]', beat).get('hosts') if isinstance(beat, dict) else None
    read: set[str] = {str(h) for h in cast('list[object]', hosts)} if isinstance(hosts, list) else set()
    for forge in sorted({key.rsplit('#', 1)[0] for key in keys} - read):
        door = 'declare its checkout under [repos] in the machine file, then python -m dev_lab.dev.forgefeed start'
        found.append((f'no hearer reads {forge}', door))
    return found


# ORIGINAL: 2026-11-30, a repo's declared forum threads, heard at SessionStart
__provenance__ = ('original',)

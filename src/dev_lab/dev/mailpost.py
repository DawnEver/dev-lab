"""A message handed to the resident hearer, which posts it: what a send costs is one small file (toolchain D298).

The hearer of a machine runs all day, holds the forge credential and an open way to the mail server. A send of its own
starts an interpreter, loads the forge client, asks git for the credential and opens a connection, for a post the
server answers in 0.05 s (measured 2026-12-30: 1.9 s to 3.4 s a message). So :func:`hand_over` writes the message under
:func:`spool` and waits for the answer file, and :func:`post_waiting` is the hearer's half.

ONE SIDE HOLDS A MESSAGE AT ANY TIME. ``<id>.out`` is taken by renaming it, by the hearer to post it or by the sender to
post it itself, and a rename has one winner: a message is never posted twice. A hearer that is not live
(:func:`live`: its beat is older than :data:`LIVE_S`) is not asked. A message taken and never answered is said as
:class:`Unanswered`, never sent again: it may have arrived.

``python -m dev_lab.dev.mailpost`` prints the spool's path: a sender that is no Python program (the session bridge's
``mail_send`` tool) keeps the same rules there -- ``live``, ``<id>.out``, ``<id>.ans`` -- and starts no interpreter.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from typing import TYPE_CHECKING, Final

from lab_commons import home as _home
from lab_commons.compute.durable import atomic_write
from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

__all__ = ['Unanswered', 'beat', 'hand_over', 'live', 'post_waiting', 'spool', 'sweep']

#: How old the hearer's beat may be for a sender to hand it a message.
LIVE_S: Final = 5.0
#: How long a sender leaves a message nobody has taken before it takes it back.
TAKE_S: Final = 2.0
#: How long a sender waits for the answer to a message the hearer took.
ANSWER_S: Final = 30.0
#: How often a sender looks for the answer.
LOOK_S: Final = 0.01
#: How old an answer nobody read is dropped.
_STALE_S: Final = 600.0


class Unanswered(OSError):
    """The hearer took the message and gave no answer in time: it may have been posted."""


def spool() -> Path:
    """Where messages wait for this machine's hearer."""
    return _home.home() / 'mailpost'


def beat() -> None:
    """The hearer says it is taking messages, now."""
    root = spool()
    root.mkdir(parents=True, exist_ok=True)
    (root / 'live').touch()


def live(now: float | None = None) -> bool:
    """Whether a hearer took messages within :data:`LIVE_S`."""
    try:
        seen = (spool() / 'live').stat().st_mtime
    except OSError:
        return False
    return abs((time.time() if now is None else now) - seen) <= LIVE_S


def _taken(path: Path, name: str) -> Path | None:
    """*path* renamed to end in *name*, or ``None`` when the other side took it first."""
    mine = path.with_suffix(name)
    try:
        path.rename(mine)
    except OSError:
        return None
    return mine


def _read(answer: Path, *, until: float) -> str:
    """*answer*'s text; Windows refuses the file while its writer's rename or a scanner still holds it.

    2026-12-31: a send whose message was posted ended in a bare ``PermissionError`` here.
    """
    while True:
        try:
            return answer.read_text(encoding='utf-8')
        except PermissionError:
            if time.monotonic() > until:
                msg = f'the hearer took the message and its answer {answer} cannot be read: it may have been posted'
                raise Unanswered(msg) from None
            time.sleep(LOOK_S)


def hand_over(
    message: Mapping[str, str], *, take_s: float = TAKE_S, answer_s: float = ANSWER_S
) -> dict[str, str] | None:
    """The hearer's answer to *message* (``{id}``, or ``{refused}``); ``None``: the sender posts it itself.

    Raises:
        Unanswered: the hearer took it and did not answer within *answer_s*.

    """
    if not live():
        return None
    out = spool() / f'{os.urandom(16).hex()}.out'
    atomic_write(out, json.dumps(dict(message)).encode())
    answer = out.with_suffix('.ans')
    started = time.monotonic()
    while not answer.exists():
        waited = time.monotonic() - started
        if waited > take_s and out.exists() and (back := _taken(out, '.back')) is not None:
            back.unlink()
            return None
        if waited > answer_s:
            msg = f'the hearer took the message and gave no answer in {answer_s:.0f} s: it may have been posted'
            raise Unanswered(msg)
        time.sleep(LOOK_S)
    found = json.loads(_read(answer, until=started + answer_s))
    with contextlib.suppress(OSError):  # the spool's own sweep takes one still held
        answer.unlink()
    return None if 'unreachable' in found else {str(key): str(value) for key, value in found.items()}


def post_waiting(post: Callable[[Mapping[str, str]], str]) -> int:
    """The hearer's half: take each waiting message, *post* it, answer its sender; how many were taken.

    *post* answers the message id. Its ``ValueError`` is the server's refusal, said to the sender; its ``OSError`` says
    the server is not reachable from here, and the sender goes its own way.
    """
    waiting = sorted(spool().glob('*.out'), key=lambda p: p.name)
    done = 0
    for out in waiting:
        if (mine := _taken(out, '.taken')) is None:
            continue
        done += 1
        try:
            answer = {'id': post(json.loads(mine.read_text(encoding='utf-8')))}
        except ValueError as refused:
            answer = {'refused': str(refused)}
        except OSError as unreachable:
            answer = {'unreachable': str(unreachable)}
        atomic_write(mine.with_suffix('.ans'), json.dumps(answer).encode())
        mine.unlink()
    return done


def sweep(now: float | None = None) -> None:
    """Drop what a killed sender left: an answer, or a half-written file, nobody read for :data:`_STALE_S`."""
    limit = (time.time() if now is None else now) - _STALE_S
    for path in [*spool().glob('*.ans'), *spool().glob('*.tmp')]:
        try:
            if path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            continue  # its sender read it just now


if __name__ == '__main__':
    emit(str(spool()))


# ORIGINAL: 2026-12-30, a send cost up to 3.4 s for a post answered in 0.05 s
__provenance__ = ('original',)

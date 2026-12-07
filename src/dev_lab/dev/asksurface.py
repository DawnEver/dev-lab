"""ASKS REACH THE USER BY HOOK (PROPOSED): an integrator session cannot end a turn over a question it never showed.

``task ask`` (:mod:`dev_lab.dev.taskasks`) only writes the ledger, and a question reached the user only when the
integrator remembered ``task present`` (measured 2026-12-07: questions sat up to 2 days unseen). Two hook rows of the
integrator's session close that gap:

* ``UserPromptSubmit`` (``prompt``): the due questions, injected as context with the door;
* ``Stop`` (``stop``): the stop is held while any question is due -- on EVERY stop, not once per turn -- and the reason
  names the one door, ``task present``, which presents and stamps them.

A question is DUE (:func:`due`) when it was asked :data:`SURFACE_AFTER` ago and never presented, or presented
:data:`RESURFACE_AFTER` ago and still unruled (``task present`` re-presents it and re-stamps its ``presented`` time).

Only an integrator session hears it (:func:`dev_lab.dev.hpcaccount.session.held`); a seat never does. It stays a cheap
read: the ledger is read in-process, never a subprocess, and the role proof (its consent-client import) runs only
when a question is due.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, TextIO

from lab_commons.log import emit

from dev_lab.dev import taskjournal
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_lab.dev.taskjournal import Ask

__all__ = ['DOOR', 'RESURFACE_AFTER', 'SURFACE_AFTER', 'due', 'main', 'open_asks', 'since']

#: The one door that clears a due question: present the batch to the user.
DOOR: Final = 'python -m dev_lab.dev.task present'
#: How long a question may stay ``asked`` before it surfaces (``task asks --older 30m``).
SURFACE_AFTER: Final = timedelta(minutes=30)
#: How long a ``presented`` question may stay unruled before it surfaces again.
RESURFACE_AFTER: Final = timedelta(hours=4)


def since(one: Ask) -> datetime:
    """When *one* was asked: its stamp, else its line's date."""
    return one.asked_at or datetime.fromisoformat(one.date).replace(tzinfo=UTC)


def open_asks(root: Path, slug: str | None = None) -> list[tuple[str, Ask]]:
    """Every open question ``(slug, ask)`` of the ledger's open tasks (or of *slug*), oldest first."""
    found: list[tuple[str, Ask]] = []
    for head in sorted(root.glob('*/TASK.md')):
        record = taskjournal.record(head.parent, strict=False)
        if record is None or record.status != 'open' or slug not in {None, record.slug}:
            continue
        found += [(record.slug, a) for a in record.journal.asks if a.open]
    return sorted(found, key=lambda pair: (since(pair[1]), pair[0], pair[1].n))


def due(root: Path, *, now: datetime | None = None) -> list[tuple[str, Ask]]:
    """The open questions owed to the user now: asked past :data:`SURFACE_AFTER`, presented past the resurface."""
    at = (now or datetime.now(UTC)).astimezone(UTC)
    return [
        (where, one)
        for where, one in open_asks(root)
        if (one.state == 'asked' and at - since(one) >= SURFACE_AFTER)
        or (one.state == 'presented' and at - (one.presented_at or since(one)) >= RESURFACE_AFTER)
    ]


def _listed(batch: list[tuple[str, Ask]], at: datetime) -> str:
    def age(span: timedelta) -> str:
        hour = timedelta(hours=1)
        return f'{int(span.total_seconds() // 60)} min' if span < hour else f'{span // hour} h'

    lines = []
    for where, one in batch:
        state = (
            f'asked {age(at - since(one))} ago, never presented'
            if one.state == 'asked'
            else f'presented {age(at - (one.presented_at or since(one)))} ago, still unruled'
        )
        lines.append(f'  {where}:Q{one.n} ({state}) {one.question}')
    return '\n'.join(lines)


def _integrator() -> bool:
    """Whether this session holds the integrator role; imported here, so a quiet ledger never pays for the proof."""
    from dev_lab.dev.hpcaccount.session import INTEGRATOR, held  # noqa: PLC0415 -- consent client, only when due

    return INTEGRATOR in held()


def main(
    argv: list[str] | None = None,
    *,
    stdin: TextIO | None = None,
    now: datetime | None = None,
    integrator: Callable[[], bool] = _integrator,
) -> int:
    """``prompt`` (UserPromptSubmit) or ``stop`` (Stop): surface the due questions to an integrator session."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] not in (['prompt'], ['stop']):
        emit(f'[task] asksurface takes prompt or stop, not {args!r}', err=True)
        return 2
    (stdin or sys.stdin).read()
    at = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        batch = due(ledger(), now=at)
    except LookupError, OSError, ValueError:
        return 0
    if not batch or not integrator():
        return 0
    head = f"[task] {len(batch)} question(s) await the user's ruling and have not reached them:"
    said = f'{head}\n{_listed(batch, at)}\nDoor: {DOOR} (shows the batch to the user and stamps each presented)'
    if args[0] == 'prompt':
        emit(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': said}}))
    else:
        emit(json.dumps({'decision': 'block', 'reason': said}))
    return 0


if __name__ == '__main__':
    sys.exit(main())


__provenance__ = ('original',)

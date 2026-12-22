"""THE GONE SESSION'S SCRATCH REPORT: entries no live session owns, quiet half an hour -- a DETACHED ``Stop`` row.

A scratch entry carries the session that made it (:mod:`dev_lab.dev.scratch`). When that session is gone -- or no
session ever named the entry -- no session's own ``Stop`` names it, so it would pile up unseen. This row names it to
ONE owner (user ruling integrator D178, item 4):

* the SEAT of its task: the checkout holding the scratch is on a branch naming an open task whose ledger record
  carries a ``seat:`` (:func:`task_seat`); a session working in that checkout works for that task, so it is told,
  as that seat -- the integrator is not;
* else the INTEGRATOR only (:mod:`dev_lab.dev.hpcaccount.session`, a consent-proved role): with no resolvable task
  or seat, and never any other session -- another session's leftovers are not its to clear.

DETACHED, because it is a report and not a guard (HOOK-UNDER-FIVE-SECONDS): proving the role imports the consent
client (measured 2026-11-25 at 4.7 s cumulative on a loaded box) and judging quiet walks whole trees. It runs to
completion in the background and reaches the integrator at its next context event.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons.log import emit

from dev_lab.dev._scratch_clear import RULE, by_owner, doors, hook_payload, minutes, plural, root_of, shown
from dev_lab.dev._scratch_owners import RECENT_S, Owner, touched
from dev_lab.dev.hpcaccount.session import INTEGRATOR, held
from dev_lab.dev.taskledger import ledger, task_of
from dev_lab.dev.taskmodules import fields_of

if TYPE_CHECKING:
    from typing import TextIO

__all__ = ['integrator', 'main', 'orphan_entries', 'report', 'task_seat']


def integrator(session: str) -> bool:
    """Whether *session* holds the integrator role."""
    return INTEGRATOR in held(session=session)


def task_seat(root: Path) -> tuple[str, str] | None:
    """``(task, seat)`` of the open task *root*'s branch names and its ledger ``seat:``; ``None`` with either unread."""
    try:
        task = task_of(root)
        seat = fields_of(ledger(), task.partition('@')[0]).get('seat', '').strip() if task else ''
    except ValueError, LookupError, OSError:
        return None
    return (task.partition('@')[0], seat) if task and seat else None


def orphan_entries(root: Path, session: str, *, now: float | None = None) -> list[tuple[str, Owner | None]]:
    """``[(rel, owner), ...]``: *root*'s entries no live session owns or keeps, quiet :data:`RECENT_S`."""
    stamp = time.time() if now is None else now
    return [(rel, o) for rel, o in by_owner(root, session, now=stamp)[1] if stamp - _touched(root / rel) >= RECENT_S]


def _touched(path: Path) -> float:
    """:func:`touched`, or ``inf`` (never quiet: not reported) for an entry removed mid-scan -- already gone (#1442)."""
    try:
        return touched(path)
    except FileNotFoundError:
        return float('inf')


def report(root: Path, orphans: list[tuple[str, Owner | None]], owner: tuple[str, str] | None = None) -> str:
    """The notice to *owner* (``(task, seat)``, else the integrator) naming each entry, its gone owner and its door."""
    whose = [f'{rel} ({f"gone session {o.session}" if o else "no recorded owner"})' for rel, o in orphans]
    told = f'the seat {owner[1]} of task {owner[0]}' if owner else 'the integrator'
    return (
        f'{RULE}: as {told}: {plural(whose)} of no live session, quiet {minutes(RECENT_S)}: {shown(whose)}; '
        + doors(root, [rel for rel, _ in orphans])
    )


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """The ``Stop`` row: name ownerless entries to their task's seat, else the integrator; else silent. Always 0."""
    del argv
    payload = hook_payload(stdin or sys.stdin)
    if payload is None or payload.get('stop_hook_active'):
        return 0
    found = root_of(Path(payload.get('cwd') or Path.cwd()).resolve())
    session = str(payload['session_id'])
    if found is None or not by_owner(found[0], session, now=time.time())[1]:
        return 0
    owner = task_seat(found[0])
    if owner is None and not integrator(session):
        return 0
    if orphans := orphan_entries(found[0], session):
        emit(json.dumps({'systemMessage': report(found[0], orphans, owner)}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

"""A SESSION LANDS IN ITS SEAT'S TASK: seat -> task is the inversion of each open task's ``seat`` field.

The ledger is the single source (D427, batch 611d84; changed only by ``task seat``): each module task's ``TASK.md``
declares its ``seat``; this module inverts that, it adds no table. A seat may hold several tasks (co-seats).

* :func:`seat_tasks` -- the open tasks whose ``seat`` is this session's seat (its machine,
  :func:`dev_lab.dev.taskauthority.seat`).
* :func:`resolve` -- ``task start <feature>``: the seat's ONE task, else refused listing the candidates.
* :func:`umbrella_refusal` -- the pre-push ``session-branch`` P7 judges a NEW ``pr/<umbrella>/<feature>``: an
  umbrella task is one that open module tasks name in their ``umbrella`` field (PROPOSED key); a new head on it is
  refused naming the module door, unless the umbrella's own ``umbrella_seats`` or ``umbrella_features`` (PROPOSED
  keys: comma lists of seats, and feature prefixes) admit it -- the integrator's cross-cutting work.
* :func:`main` ``session-start`` -- the SessionStart line naming the seat's task(s) and the ``task start`` door.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev._task_record import ARCHIVE
from dev_lab.dev.taskjournal import frontmatter

__all__ = ['START_DOOR', 'main', 'modules_of', 'own_seat', 'resolve', 'seat_line', 'seat_tasks', 'umbrella_refusal']

START_DOOR: Final = 'python -m dev_lab.dev.task start'
_UMBRELLA: Final = 'umbrella'


def _open_fields(tasks: Path) -> dict[str, dict[str, str]]:
    """Each OPEN task's frontmatter in the ledger *tasks*, by slug."""
    found: dict[str, dict[str, str]] = {}
    if not tasks.is_dir():
        return found
    for folder in sorted(tasks.iterdir()):
        if not folder.is_dir() or folder.name.startswith('.') or folder.name == ARCHIVE:
            continue
        try:
            fields = frontmatter((folder / 'TASK.md').read_text(encoding='utf-8'))
        except OSError:
            continue
        if fields.get('status') == 'open':
            found[folder.name] = fields
    return found


def _items(value: str) -> list[str]:
    return [one.strip() for one in value.split(',') if one.strip()]


def own_seat() -> str:
    """The session's seat: its machine (:func:`dev_lab.dev.taskauthority.seat`)."""
    from dev_lab.dev.taskauthority import seat  # noqa: PLC0415 -- the machine file, only when no seat is given

    return seat()[0]


def seat_tasks(tasks: Path, seat: str) -> list[str]:
    """The open tasks in *tasks* whose ``seat`` field is *seat* (case-insensitive), sorted."""
    want = seat.strip().lower()
    return [slug for slug, f in _open_fields(tasks).items() if want and f.get('seat', '').strip().lower() == want]


def modules_of(tasks: Path, umbrella: str) -> list[str]:
    """The open module tasks in *tasks* whose ``umbrella`` field names *umbrella*, sorted."""
    return [slug for slug, f in _open_fields(tasks).items() if f.get(_UMBRELLA, '').strip() == umbrella]


def _door(seat: str, mine: Sequence[str]) -> str:
    task = mine[0] if len(mine) == 1 else '<module-task>'
    own = f"seat {seat}'s task: {', '.join(mine)}" if mine else f'seat {seat} holds no module task in the ledger'
    return f'Door: {START_DOOR} {task}/<feature> ({own})'


def resolve(tasks: Path, feature: str, seat: str) -> str:
    """``<task>/<feature>`` for ``task start <feature>``; ValueError naming the candidates when not exactly one."""
    mine = seat_tasks(tasks, seat)
    if len(mine) == 1:
        return f'{mine[0]}/{feature}'
    seated = sorted(f'{slug} ({f["seat"]})' for slug, f in _open_fields(tasks).items() if f.get('seat'))
    why = f'seat {seat} holds {len(mine)} tasks ({", ".join(mine)})' if mine else f'seat {seat} holds no task'
    msg = (
        f'task start {feature}: {why}, so no task resolves.\nDoor: {START_DOOR} <task>/{feature}; '
        f'seated tasks: {", ".join(seated) or "none"}'
    )
    raise ValueError(msg)


def umbrella_refusal(tasks: Path, slug: str, feature: str, seat: str) -> str | None:
    """Why a NEW head ``pr/<slug>/<feature>`` from *seat* is refused: *slug* is an umbrella; ``None`` otherwise."""
    fields = _open_fields(tasks)
    modules = modules_of(tasks, slug)
    if not modules:
        return None
    own = fields.get(slug, {})
    if seat.lower() in {s.lower() for s in _items(own.get('umbrella_seats', ''))}:
        return None
    if any(feature.startswith(prefix) for prefix in _items(own.get('umbrella_features', ''))):
        return None
    return (
        f'{slug} is an umbrella task (its module tasks: {", ".join(modules)}); new work lands on a module task, '
        f'not a new pr/{slug}/{feature}.\n{_door(seat, seat_tasks(tasks, seat))}'
    )


def seat_line(tasks: Path, seat: str) -> str:
    """The one SessionStart line: the seat's task(s) and the ``task start`` door."""
    mine = seat_tasks(tasks, seat)
    if not mine:
        return (
            f'[task] seat {seat} holds no seated task; {START_DOOR} <task>/<feature> (python -m dev_lab.dev.task list)'
        )
    if len(mine) == 1:
        return f'[task] seat {seat} works task {mine[0]}: {START_DOOR} <feature> (or {mine[0]}/<feature>)'
    return f'[task] seat {seat} works tasks {", ".join(mine)}: {START_DOOR} <task>/<feature>'


def main(argv: Sequence[str] | None = None) -> int:
    """``session-start``: print :func:`seat_line`; silent when no ledger resolves. Always exit 0."""
    words = list(sys.argv[1:] if argv is None else argv)
    if words[:1] != ['session-start']:
        emit('usage: python -m dev_lab.dev.taskseat session-start', err=True)
        return 2
    from dev_lab.dev.taskledger import ledger  # noqa: PLC0415

    try:
        emit(seat_line(ledger(), own_seat()))
    except LookupError, OSError, ValueError:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())

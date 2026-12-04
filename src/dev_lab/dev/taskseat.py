"""A SESSION LANDS IN ITS SEAT'S TASK: seat -> task is the inversion of each open task's ``seat`` field.

The ledger is the single source (D427, batch 611d84; changed only by ``task seat``): each module task's ``TASK.md``
declares its ``seat``; this module inverts that and adds no table. A seat may hold several tasks (co-seats).

THE UMBRELLA (D477): the ONE open task whose ``TASK.md`` declares ``umbrella: true``; every other open task in the
same ledger is its child. Its ``umbrella_features`` (feature prefixes, e.g. ``["frozen-", "main-red", "ledger-"]``)
admit the integrator's cross-cutting work on it.

THE SESSION'S SEAT (:func:`own_seat`) is a per-session name (``WS5-1``), not the machine (``WS5``). No declared
per-session source exists yet; PROPOSED: the harness launch exports ``LAB_SEAT`` (:data:`SEAT_ENV`). Unset, the seat
is unresolved and every answer LISTS the tasks seated on this machine's seats (``<machine>-*``), never guessing one.

* :func:`resolve` -- ``task start <feature>``: the seat's ONE task, else refused listing the candidates.
* :func:`umbrella_refusal` -- the pre-push ``session-branch`` P7 judges a NEW ``pr/<umbrella>/<feature>``.
* :func:`main` ``session-start`` -- the SessionStart line naming the seat's task(s) and the ``task start`` door.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

from lab_commons.log import emit

from dev_lab.dev import harness
from dev_lab.dev._task_record import ARCHIVE
from dev_lab.dev.harness import SEAT_ENV
from dev_lab.dev.taskjournal import frontmatter

__all__ = [
    'START_DOOR',
    'Seat',
    'candidates',
    'main',
    'own_seat',
    'resolve',
    'seat_line',
    'umbrella_of',
    'umbrella_refusal',
]

START_DOOR: Final = 'python -m dev_lab.dev.task start'
_QUOTES: Final = '\'"'


class Seat(NamedTuple):
    """A session's seat *name* (``None`` when undeclared) on its *machine*."""

    name: str | None
    machine: str

    def label(self) -> str:
        """The seat as a refusal names it: its name, else the machine marked unresolved."""
        return self.name or f'{self.machine}-? ({SEAT_ENV} unset)'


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
    """A frontmatter list, ``["a", "b"]`` or ``a, b``."""
    return [one.strip().strip(_QUOTES) for one in value.strip().strip('[]').split(',') if one.strip().strip(_QUOTES)]


def own_seat(env: Mapping[str, str] | None = None) -> Seat:
    """The session's seat: :data:`SEAT_ENV`'s name (PROPOSED source) on this machine."""
    from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only when asked

    return Seat(harness.context(env).seat or None, machine_name(env))


def candidates(tasks: Path, seat: Seat) -> list[str]:
    """The seat's tasks (its declared name), else the tasks seated on its machine's seats (``<machine>-*``)."""

    def holds(declared: str) -> bool:
        if seat.name is not None:
            return declared == seat.name.lower()
        machine = seat.machine.lower()
        return declared == machine or declared.startswith(f'{machine}-')

    return [s for s, f in _open_fields(tasks).items() if (d := f.get('seat', '').strip().lower()) and holds(d)]


def umbrella_of(tasks: Path) -> tuple[str, list[str], list[str]] | None:
    """``(umbrella, its children, its admitted feature prefixes)`` of the ledger *tasks*, or ``None``."""
    fields = _open_fields(tasks)
    marked = [slug for slug, f in fields.items() if f.get('umbrella', '').strip().lower() == 'true']
    if not marked:
        return None
    umbrella = marked[0]
    return umbrella, [s for s in fields if s != umbrella], _items(fields[umbrella].get('umbrella_features', ''))


def _door(feature: str, seat: Seat, mine: Sequence[str]) -> str:
    if seat.name is not None and len(mine) == 1:
        return f"Door: {START_DOOR} {mine[0]}/{feature} (seat {seat.name}'s task)"
    own = ', '.join(mine) or 'none'
    whose = f"seat {seat.name}'s tasks" if seat.name else f'tasks seated on {seat.machine}-* ({SEAT_ENV} unset)'
    return f'Door: {START_DOOR} <task>/{feature} ({whose}: {own})'


def resolve(tasks: Path, feature: str, seat: Seat) -> str:
    """``<task>/<feature>`` for ``task start <feature>``; ValueError listing the candidates unless exactly one."""
    mine = candidates(tasks, seat)
    if seat.name is not None and len(mine) == 1:
        return f'{mine[0]}/{feature}'
    why = f'seat {seat.label()} resolves {len(mine)} task(s), and a task is never guessed'
    msg = f'task start {feature}: {why}.\n{_door(feature, seat, mine)}'
    raise ValueError(msg)


def umbrella_refusal(tasks: Path, slug: str, feature: str, seat: Seat) -> str | None:
    """Why a NEW head ``pr/<slug>/<feature>`` is refused: *slug* is the umbrella; ``None`` otherwise."""
    found = umbrella_of(tasks)
    if found is None or found[0] != slug or not found[1]:
        return None
    _, children, admitted = found
    if any(feature.startswith(prefix) for prefix in admitted):
        return None
    return (
        f'{slug} is the umbrella task (children: {", ".join(children)}); new work lands on a module task, '
        f'not a new pr/{slug}/{feature}.\n{_door("<feature>", seat, candidates(tasks, seat))}'
    )


def seat_line(tasks: Path, seat: Seat) -> str:
    """The one SessionStart line: the seat's task(s) and the ``task start`` door."""
    mine = candidates(tasks, seat)
    if seat.name is not None and len(mine) == 1:
        return f'[task] seat {seat.name} works task {mine[0]}: {START_DOOR} <feature> (or {mine[0]}/<feature>)'
    return f'[task] seat {seat.label()}: {_door("<feature>", seat, mine)}'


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

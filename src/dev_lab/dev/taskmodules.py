"""NEW WORK LANDS ON A MODULE TASK, NAMED EXPLICITLY: the umbrella marks itself; nothing derives a seat (D480).

A session resumes and forks, so no seat read at start-up names its task (D480): ``task start <task>/<feature>``
names the task, and every answer here is about the LEDGER, never about who asks.

THE UMBRELLA (D477): the ONE open task whose ``TASK.md`` declares ``umbrella: true``; every other open task in the
same ledger is a module task under it. Its ``umbrella_features`` (feature prefixes, ``["frozen-", "main-red",
"ledger-"]``) admit the integrator's cross-cutting work on it. The refusal is DATA: it holds only once
``umbrella: true`` is written (D478: v1-migration's is written after #1448 lands), with no clock or case in code.

* :func:`umbrella_refusal` -- the pre-push ``session-branch`` P7 judges a NEW ``pr/<umbrella>/<feature>``.
* :func:`unnamed` -- ``task start <feature>`` with no task: refused listing the open module tasks.
* :func:`main` ``session-start`` -- the SessionStart line: the open module tasks and the ``task start`` door, read
  from a fresh ledger (:func:`dev_lab.dev.taskpublish.refresh`; one it cannot make fresh is named after them).
* :func:`rulings_digest` -- THE RULINGS REACH EVERY SESSION (U-RULINGS-MEMORY, PROPOSED): a session on
  ``pr/<task>/...`` starts with its task's standing and newest live rulings (bounded, one line each), the check
  door to run BEFORE asking the user for a decision (:data:`CHECK_DOOR`) and the door to the full ruling.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev._task_record import ARCHIVE
from dev_lab.dev.taskjournal import digest, frontmatter, record

__all__ = [
    'CHECK_DOOR',
    'START_DOOR',
    'main',
    'module_tasks',
    'rulings_digest',
    'start_line',
    'umbrella_of',
    'umbrella_refusal',
    'unnamed',
]

START_DOOR: Final = 'python -m dev_lab.dev.task start'
#: The cheap "is there a ruling on X?" check, run before asking the user for a decision.
CHECK_DOOR: Final = 'python -m dev_lab.dev.task rulings <term> --live-only'
#: The digest's bounds: at most this many rulings, each one line of at most this many characters.
DIGEST_LIMIT: Final = 8
DIGEST_WIDTH: Final = 160
_QUOTES: Final = '\'"'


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


def umbrella_of(tasks: Path) -> tuple[str, list[str]] | None:
    """``(umbrella, its admitted feature prefixes)`` of the ledger *tasks*, or ``None`` when none is marked."""
    for slug, fields in _open_fields(tasks).items():
        if fields.get('umbrella', '').strip().lower() == 'true':
            return slug, _items(fields.get('umbrella_features', ''))
    return None


def module_tasks(tasks: Path) -> list[str]:
    """The open tasks of *tasks* other than the umbrella, sorted."""
    found = umbrella_of(tasks)
    return [slug for slug in _open_fields(tasks) if found is None or slug != found[0]]


def _door(feature: str, tasks: Path) -> str:
    return f'Door: {START_DOOR} <task>/{feature} (open module tasks: {", ".join(module_tasks(tasks)) or "none"})'


def unnamed(tasks: Path, feature: str) -> str:
    """Why ``task start <feature>`` with no task is refused: a task is named, never derived (D480)."""
    return (
        f'task start {feature} names no task, and a task is never derived from a seat (D480).\n{_door(feature, tasks)}'
    )


def umbrella_refusal(tasks: Path, slug: str, feature: str) -> str | None:
    """Why a NEW head ``pr/<slug>/<feature>`` is refused: *slug* is the umbrella and *feature* no admitted prefix."""
    found = umbrella_of(tasks)
    if found is None or found[0] != slug or any(feature.startswith(prefix) for prefix in found[1]):
        return None
    admitted = ', '.join(found[1]) or 'none'
    return (
        f'{slug} is the umbrella task (umbrella: true); a new pr/{slug}/<feature> is only cross-cutting work whose '
        f'feature starts with {admitted}, and {feature} does not.\n{_door("<feature>", tasks)}'
    )


def start_line(tasks: Path) -> str:
    """The one SessionStart line: the open module tasks and the ``task start`` door."""
    return f'[task] new work lands on a module task, named: {_door("<feature>", tasks)[len("Door: ") :]}'


def rulings_digest(cwd: Path) -> str:
    """The SessionStart rulings digest of the open task *cwd*'s branch names; ``''`` when it names none."""
    from dev_lab.dev._task_record import current  # noqa: PLC0415
    from dev_lab.dev.taskledger import ledger  # noqa: PLC0415

    if (slug := current(cwd)) is None or (found := record(ledger() / slug, strict=False)) is None:
        return ''
    lines = digest(found.journal, limit=DIGEST_LIMIT, width=DIGEST_WIDTH)
    head = (
        f'[task] {slug} rulings already made -- never ask the user again what one rules. Before asking for a '
        f'decision: {CHECK_DOOR}; the full journal: python -m dev_lab.dev.task show {slug}'
    )
    return '\n'.join([head, *(f'  {line}' for line in lines)])


def main(argv: Sequence[str] | None = None) -> int:
    """``session-start``: print :func:`start_line`; silent when no ledger resolves. Always exit 0."""
    words = list(sys.argv[1:] if argv is None else argv)
    if words[:1] != ['session-start']:
        emit('usage: python -m dev_lab.dev.taskmodules session-start', err=True)
        return 2
    from dev_lab.dev.taskledger import ledger  # noqa: PLC0415
    from dev_lab.dev.taskpublish import refresh  # noqa: PLC0415

    try:
        stale = refresh(ledger())
        emit(start_line(ledger()))
        if said := rulings_digest(Path.cwd()):
            emit(said)
        if stale:
            emit(f'{stale}\n[task] the rulings above may miss the newest: run the door before relying on them')
    except LookupError, OSError:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())

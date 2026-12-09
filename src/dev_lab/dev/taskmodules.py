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

THE MODULES A TASK CARRIES (D506): ``TASK.md`` is the ONLY home of assignment. Its ``modules:`` key lists the
repo-relative module paths the task carries (``modules: ["src/pkg/models", "rust/crates/models"]``), beside its one
``seat:``; a locked document's row names only its owning MODULE (:mod:`dev_lab.dev.famtests.moduleowners`), and
row -> module -> task -> seat is derived here:

* :func:`module_owner` -- the open task whose module is the longest whole-component prefix of a path, and its seat;
* :func:`check_modules` -- a ``modules:`` value as the write door admits it: module paths, none another open task
  claims (refused naming both); written by ``task modules`` (:func:`dev_lab.dev.taskbatch.set_modules`).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, NamedTuple

from lab_commons.log import emit

from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev._task_record import ARCHIVE
from dev_lab.dev.taskjournal import digest, frontmatter, record

__all__ = [
    'CHECK_DOOR',
    'MODULES_DOOR',
    'START_DOOR',
    'Owner',
    'check_modules',
    'claims',
    'fields_of',
    'is_module_path',
    'main',
    'module_owner',
    'module_tasks',
    'modules_of',
    'open_slugs',
    'rulings_digest',
    'seats',
    'start_line',
    'umbrella_of',
    'umbrella_refusal',
    'unnamed',
]

START_DOOR: Final = 'python -m dev_lab.dev.task start'
#: The door that writes a task's ``modules:`` (under the user's grant, as ``task seat`` does).
MODULES_DOOR: Final = 'python -m dev_lab.dev.task request modules <slug> <module path>...'
#: The cheap "is there a ruling on X?" check, run before asking the user for a decision.
CHECK_DOOR: Final = 'python -m dev_lab.dev.task rulings <term> --live-only'
#: The digest's bounds: at most this many rulings, each one line of at most this many characters.
DIGEST_LIMIT: Final = 8
DIGEST_WIDTH: Final = 160
_QUOTES: Final = '\'"'
#: A module path: repo-relative, ``/``-separated, two or more components, none of them ``.`` or ``..``.
_MODULE: Final = re.compile(r'(?!(?:.*/)?\.\.?(?:/|$))[\w.-]+(?:/(?!\.\.?(?:/|$))[\w.-]+)+')


class Owner(NamedTuple):
    """What a module path derives to: the claimed module that covers it, its task and that task's seat."""

    module: str
    task: str
    seat: str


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


def fields_of(tasks: Path, slug: str) -> dict[str, str]:
    """Open task *slug*'s frontmatter in the ledger *tasks*; ``{}`` when it is not open."""
    return _open_fields(tasks).get(slug, {})


def seats(tasks: Path) -> list[str]:
    """Every open task's ``seat:`` in the ledger *tasks*, once each."""
    return sorted({seat for f in _open_fields(tasks).values() if (seat := f.get('seat', '').strip())})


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


def open_slugs(tasks: Path) -> list[str]:
    """Every open task of the ledger *tasks*, the umbrella included, sorted."""
    return list(_open_fields(tasks))


def is_module_path(text: str) -> bool:
    """Whether *text* is a module path: repo-relative, two or more ``/``-separated components, no ``.`` or ``..``."""
    return _MODULE.fullmatch(text) is not None


def modules_of(fields: dict[str, str]) -> list[str]:
    """The ``modules:`` a task's frontmatter *fields* declare, in order; ``[]`` when none."""
    return _items(fields.get('modules', ''))


def _claimed(found: dict[str, dict[str, str]]) -> dict[str, str]:
    """Map module -> task over the frontmatters *found*; refused naming both tasks when two claim one module."""
    owners: dict[str, str] = {}
    for slug, fields in found.items():
        for module in modules_of(fields):
            if (other := owners.setdefault(module, slug)) != slug:
                msg = (
                    f'{module} is claimed by both {other} and {slug}: a module belongs to ONE open task (D506).\n'
                    f'Door: {MODULES_DOOR} moves it, under the user`s grant'
                )
                raise TaskRefused(msg)
    return owners


def claims(tasks: Path) -> dict[str, str]:
    """Every module an OPEN task of the ledger *tasks* claims, to that task; refused when two claim one module."""
    return _claimed(_open_fields(tasks))


def module_owner(tasks: Path, path: str) -> Owner | None:
    """The open task carrying *path*: its claimed module with the LONGEST whole-component prefix of *path* wins.

    ``None`` when no open task's ``modules:`` covers *path*; refused when two open tasks claim one module.
    """
    found = _open_fields(tasks)
    owners = _claimed(found)
    wanted = path.strip().strip('/')
    covering = [m for m in owners if wanted == m or wanted.startswith(m + '/')]
    if not covering:
        return None
    module = max(covering, key=lambda m: m.count('/'))
    return Owner(module, owners[module], found[owners[module]].get('seat', '').strip())


def check_modules(tasks: Path, slug: str, modules: Sequence[str]) -> list[str]:
    """*modules* as task *slug*'s ``modules:`` value: module paths, none another open task claims; the list."""
    if not modules:
        msg = f'task modules {slug} names no module: list the module paths it carries ({MODULES_DOOR})'
        raise TaskRefused(msg)
    for module in modules:
        if not is_module_path(module):
            msg = (
                f'{module!r} is no module path: a module is a repo-relative path such as src/pkg/models '
                '(two or more /-separated components; no leading or trailing slash, backslash, blank or ..)'
            )
            raise TaskRefused(msg)
    found = {k: v for k, v in _open_fields(tasks).items() if k != slug}
    _claimed({**found, slug: {'modules': ', '.join(modules)}})
    return list(modules)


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


__provenance__ = ('original',)

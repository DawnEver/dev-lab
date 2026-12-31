"""EVERY SOURCE FILE HAS ONE OWNING TASK (ASSIGN-BY-MODULE; user ruling integrator D178, item 2).

Assignment lives in a task's ``TASK.md`` ``modules:`` (:mod:`dev_lab.dev.taskmodules`), and the longest claimed
prefix derives a path's ONE owner (:func:`dev_lab.dev.taskmodules.module_owner`; two open tasks claiming one module
are refused where ``modules:`` is written). A file no task's ``modules:`` covers has no seat to fix it, so a red it
raises lands nowhere (:mod:`dev_lab.dev.trunkred` files it to the integrator).

THE UNITS JUDGED (:func:`unit_of`): every tracked file under ``src/`` or ``rust/``, and every ``data/cases/<dir>``
(a case is its directory). A repo is judged once ADOPTED: some open task's ``modules:`` covers one of its units --
the ledger is the family's, so a repo none of whose paths any task claims is not judged.

* ``commit`` -- the ``owned-files`` pre-commit row: a unit the commit ADDS (``HEAD`` holds none of it) that no open
  task covers is refused,
  naming the door that claims it for the branch's own task, with no grant (``task own``,
  :func:`dev_lab.dev.taskbatch.own`). A ledger that cannot be read is
  said and the commit passes: the forge-side ratchet still counts it. A MERGE commit (``MERGE_HEAD`` present) is
  judged only on what it writes itself: a file arriving byte-identical from a merged parent is that parent's (a
  sync from the trunk or a stacked parent carries units other tasks added), so only a path whose staged content
  differs from EVERY parent's version -- the resolution's own -- is attributed to the commit.
  A changed file ANOTHER task owns is named with the seat that answers for it (:func:`foreign`): a hint, no refusal.
* the RATCHET (:func:`assert_unowned_may_only_fall`) -- the units ALREADY unowned are reported, not refused, so a
  trunk that predates the rule stays green: a consumer pins their count, which may only fall.
* ``census`` -- every unowned unit of the checkout, one per line, and their count.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final

from lab_commons import launch
from lab_commons.log import emit

from dev_lab.dev import taskledger
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.taskmodules import claims, module_owner

__all__ = ['HOOK_ID', 'RULE', 'assert_unowned_may_only_fall', 'foreign', 'is_case', 'main', 'unit_of', 'unowned']

#: The rule this row enforces.
RULE: Final = 'ASSIGN-BY-MODULE'
#: The pre-commit row.
HOOK_ID: Final = 'owned-files'
_SOURCE: Final = ('src/', 'rust/')
_CASES: Final = 'data/cases/'
_GIT: Final = shutil.which('git') or 'git'
_SHOWN: Final = 20
_FEW: Final = 3


def unit_of(path: str) -> str | None:
    """The unit *path* belongs to: itself under ``src/``/``rust/``, its ``data/cases/<dir>``; ``None`` otherwise."""
    path = path.replace('\\', '/').strip('/')
    if path.startswith(_CASES):
        head, _, rest = path.removeprefix(_CASES).partition('/')
        return f'{_CASES}{head}' if rest else path
    return path if path.startswith(_SOURCE) else None


def is_case(unit: str) -> bool:
    """Whether *unit* is a case directory, a unit of its own."""
    return unit.startswith(_CASES)


def _covered(unit: str, modules: Iterable[str]) -> bool:
    return any(unit == m or unit.startswith(m.rstrip('/') + '/') for m in modules)


def unowned(tasks: Path, paths: Iterable[str]) -> list[str]:
    """The units of *paths* no open task of the ledger *tasks* covers; ``[]`` in a repo no task claims a unit of."""
    modules = list(claims(tasks))
    units = sorted({u for p in paths if (u := unit_of(p)) is not None})
    missing = [u for u in units if not _covered(u, modules)]
    return missing if len(missing) < len(units) else []


def _door(units: Sequence[str], *, merge: bool = False, slug: str | None = None) -> str:
    shown = ', '.join(units[:_SHOWN]) + (f', +{len(units) - _SHOWN} more' if len(units) > _SHOWN else '')
    whose = (
        ' written by this merge itself (content no parent holds: your side or the resolution wrote it; a file '
        "arriving unchanged from a merged parent is that parent's and is not judged)"
        if merge
        else ''
    )
    return (
        f'{RULE}: {len(units)} file(s) no task owns{whose}: {shown}. Every source file and every data/cases/<dir> '
        f"belongs to ONE task's modules\nDoor: python -m dev_lab.dev.task own {slug or '<slug>'} "
        f'{" ".join(units[:_SHOWN])} '
        '(the task that will fix it; no grant, a file nobody owns is taken from nobody), then commit again'
    )


def foreign(tasks: Path, paths: Iterable[str], slug: str | None) -> str:
    """The hint for changed *paths* another open task owns: each such task, its seat and its files; ``''`` for none.

    A hint and no refusal (user rulings integrator D191, D274): the author sends the change to the one session that
    answers for those files, or knows why not.
    """
    held: dict[tuple[str, str], list[str]] = {}
    for path in sorted(paths):
        owner = module_owner(tasks, path) if slug and unit_of(path) else None
        if owner is not None and owner.task != slug:
            held.setdefault((owner.task, owner.seat), []).append(path)
    return '\n'.join(
        f'[{HOOK_ID}] {len(files)} file(s) of task {task}, for which {seat or "no seat yet"} answers: '
        f'{", ".join(files[:_FEW])}{" ..." if len(files) > _FEW else ""} -- tell them: '
        f'python -m dev_lab.dev.mail send {seat or "<SEAT>"} --body-file -'
        for (task, seat), files in held.items()
    )


def assert_unowned_may_only_fall(*, root: Path, tasks: Path, pinned: int) -> None:
    """The ratchet: *root*'s tracked units no task owns number exactly *pinned*.

    Raises:
        AssertionError: more (each named, with the door) or fewer (lower the pin to the new count).

    """
    found = unowned(tasks, _git(root, 'ls-files', '-z'))
    if len(found) > pinned:
        raise AssertionError(_door(found) + f' (pinned {pinned}: the count may only fall)')
    if len(found) < pinned:
        msg = f'{RULE}: {len(found)} unowned file(s), pinned {pinned}: lower the pin to {len(found)}'
        raise AssertionError(msg)


def _git(root: Path, *args: str) -> list[str]:
    done = launch.run([_GIT, *args], cwd=root, capture_output=True, text=True, encoding='utf-8', check=True)
    return [one for one in done.stdout.split('\0') if one]


def _held(root: Path) -> set[str]:
    """The units ``HEAD`` already holds (none before the first commit): a file added to an old case is no new unit."""
    try:
        return {u for p in _git(root, 'ls-tree', '-r', '--name-only', '-z', 'HEAD') if (u := unit_of(p))}
    except subprocess.CalledProcessError:
        return set()


def _merged_parents(root: Path) -> list[str]:
    """The commits an in-progress merge brings in (``MERGE_HEAD``, one per line for an octopus); ``[]`` otherwise."""
    merge_head = root / ''.join(_git(root, 'rev-parse', '--git-path', 'MERGE_HEAD')).strip()
    try:
        return merge_head.read_text(encoding='utf-8').split()
    except FileNotFoundError:
        return []


def _written(root: Path, paths: set[str], parents: Sequence[str]) -> set[str]:
    """The *paths* whose staged content differs from every one of *parents* (a parent lacking a path differs)."""
    for parent in parents:
        paths &= set(_git(root, 'diff', '--cached', '--no-renames', '--name-only', '-z', parent))
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    """``commit``: refuse an added unit no task owns (exit 1); ``census``: list every unowned unit. Else 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.ownedfiles', description=__doc__.splitlines()[0])
    parser.add_argument('mode', choices=('commit', 'census'))
    parser.add_argument('files', nargs='*', help='ignored: the index is read')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        root = Path(''.join(_git(Path.cwd(), 'rev-parse', '--show-toplevel')).strip())
        tracked = _git(root, 'ls-files', '-z')
        tasks = taskledger.ledger()
        missing = set(unowned(tasks, tracked))
    except (taskledger.LedgerUnresolvedError, TaskRefused, OSError, subprocess.CalledProcessError) as unread:
        emit(f'[{HOOK_ID}] not judged: {unread}', err=True)
        return 0
    if args.mode == 'census':
        emit('\n'.join([*sorted(missing), f'{len(missing)} unowned unit(s)']))
        return 0
    added = set(_git(root, 'diff', '--cached', '--name-only', '--diff-filter=A', '-z'))
    parents = _merged_parents(root)
    units = {u for p in _written(root, added, parents) if (u := unit_of(p))}
    if new := sorted((units & missing) - _held(root)):
        emit(_door(new, merge=bool(parents), slug=taskledger.slug_on(taskledger.branch_of(root))))
        return 1
    changed = _written(root, set(_git(root, 'diff', '--cached', '--name-only', '-z')), parents)
    if said := foreign(tasks, changed, taskledger.slug_on(taskledger.branch_of(root))):
        emit(said, err=True)
    return 0


# ORIGINAL: user ruling integrator D178 (2): every source file belongs to exactly one task's modules
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main())

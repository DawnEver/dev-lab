"""A TASK.md FIELD'S TEXT, and the one field write that spends no grant: a file no open task owns (:func:`own`)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from dev_lab.dev import ownedfiles, taskmodules
from dev_lab.dev._task_io import TaskRefused, locked
from dev_lab.dev._task_record import land_field, open_record
from dev_lab.dev.taskledger import ledger

__all__ = ['UNOWNED', 'front', 'modules_field', 'own']

#: What stands for the grant of a unit no task owned: there is none to spend.
UNOWNED: Final = 'unowned'


def modules_field(modules: Sequence[str]) -> str:
    """The TASK.md ``modules:`` line holding *modules*."""
    return 'modules: [' + ', '.join(f'"{m}"' for m in modules) + ']'


def front(text: str, field: str, line: str) -> str:
    """TASK.md *text* with its front-matter *field* line replaced by *line* (appended when absent)."""
    front, sep, body = text.partition('\n---\n')
    return re.sub(rf'(?m)^{field}: .*\n?', '', front).rstrip('\n') + f'\n{line}' + sep + body


def own(slug: str, units: Sequence[str], *, date: str | None = None, dry_run: bool = False) -> str:
    """Add each of *units*, a file (or case directory) no open task owns, to task *slug*'s ``modules:``; the line.

    No grant is asked: a unit nobody owns is taken from nobody, so nothing here is the user's to give (user ruling
    2026-12-30). A unit another task owns, and a directory of several, stay the ``modules`` grant's.
    """
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        for unit in units:
            if ownedfiles.unit_of(unit) != unit or not (Path(unit).suffix or ownedfiles.is_case(unit)):
                msg = (
                    f'{unit!r} is no single file under src/ or rust/, and no case directory: `task own` takes what a '
                    f'commit adds, one by one.\nDoor: name each file, or {taskmodules.MODULES_DOOR} for a directory'
                )
                raise TaskRefused(msg)
            if (owner := taskmodules.module_owner(root, unit)) is not None:
                msg = (
                    f'{unit} is owned already, by {owner.task} through {owner.module}: moving it is the user`s to '
                    f'grant.\nDoor: {taskmodules.MODULES_DOOR}'
                )
                raise TaskRefused(msg)
        held = taskmodules.modules_of(taskmodules.fields_of(root, slug))
        modules = [*held, *dict.fromkeys(units)]
        taskmodules.check_modules(root, slug, modules)
        return land_field(root, found, 'modules', said=lambda _: f'modules: + {", ".join(units)} (owned by no task)',
                          rewrite=lambda text: front(text, 'modules', modules_field(modules)),
                          message=f'chore(tasks): modules {slug}', date=date, dry_run=dry_run,
                          authority=UNOWNED)  # fmt: skip

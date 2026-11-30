"""THE DECISION GATE (#442 extension item 3): a row's subjects, its citations and its authority, judged before writing.

A task's subjects are a CLOSED table, ``<task>/subjects.toml`` (``subjects = ["acceptance", "litz"]``), grown only
by ``task decide --new-subject``. A row on a subject must cite every currently ACTIVE row of that subject by id
(``--supersedes`` replaces it, ``--cites`` keeps it, ``--retracts`` withdraws it), so finding the prior rulings is a
gate, not a habit. An ``integrator`` row never supersedes or retracts a ``user`` row: refused by name, door "ask the
user". Pure judging: :mod:`dev_lab.dev.task` writes.
"""

from __future__ import annotations

import re
import tomllib
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal
from dev_lab.dev._task_io import TaskRefused

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from dev_lab.dev.taskjournal import Journal, Record

__all__ = ['AUTHORITIES', 'TABLE', 'authority_wall', 'gate', 'subjects', 'write_subjects']

#: The closed subject table's file name in a task folder.
TABLE: Final = 'subjects.toml'
#: Who a row speaks for.
AUTHORITIES: Final = ('user', 'integrator')
_KEY: Final = re.compile(r'[a-z0-9]+(?:_[a-z0-9]+)*')


def subjects(folder: Path) -> tuple[str, ...]:
    """The closed subject table of the task at *folder*; ``()`` when it declares none."""
    table = folder / TABLE
    return tuple(tomllib.loads(table.read_text(encoding='utf-8')).get('subjects', ())) if table.is_file() else ()


def write_subjects(folder: Path, keys: Iterable[str]) -> None:
    """Write the closed subject table of *folder*: *keys*, sorted and unique."""
    listed = ', '.join(f'"{k}"' for k in sorted(set(keys)))
    (folder / TABLE).write_text(f'subjects = [{listed}]\n', encoding='utf-8', newline='\n')


def authority_wall(journal: Journal, row: str, authority: str, targets: Iterable[str]) -> None:
    """Refuse an ``integrator`` *row* whose *targets* (superseded or retracted ids) hold a ``user`` row."""
    if authority == 'user':
        return
    for cited in targets:
        n = int(cited.split(':')[0].lstrip('D'))
        if journal.authority.get(n) == 'user':
            msg = (
                f'{row} refused: D{n} is a user ruling, and an integrator row never supersedes or retracts it.\n'
                'Door: ask the user; their ruling is recorded with --authority user'
            )
            raise TaskRefused(msg)


def gate(
    found: Record, keys: Sequence[str], authority: str, *, supersedes: Sequence[str] = (), cites: Sequence[str] = (),
    retracts: Sequence[str] = (), new_subject: bool = False,
) -> tuple[str, ...]:  # fmt: skip
    """Judge a new decision of *found*; the subjects it adds to the closed table (with *new_subject*).

    Every refusal is a :class:`TaskRefused` naming its cause and door.
    """
    page = f'{found.dir.as_posix()}/subjects/<subject>.md'
    if not keys or any(not _KEY.fullmatch(k) for k in keys):
        msg = f'decide refused: a decision names snake_case subject keys, got {list(keys)}.\nDoor: --subject <key>'
        raise TaskRefused(msg)
    if authority not in AUTHORITIES:
        msg = f'decide refused: authority is one of {", ".join(AUTHORITIES)}, got {authority!r}'
        raise TaskRefused(msg)
    journal, table = found.journal, subjects(found.dir)
    cited = {c.split(':')[0] for c in (*supersedes, *cites, *retracts)}
    added: list[str] = []
    for key in keys:
        active = taskjournal.active_on(journal, key)
        if key not in table:
            if not new_subject:
                msg = (
                    f'decide refused: {key} is not in the closed subject table {found.dir.as_posix()}/{TABLE} '
                    f'(declared: {", ".join(table) or "none"}).\nDoor: name a declared subject, or --new-subject to '
                    f'declare {key}'
                )
                raise TaskRefused(msg)
            added.append(key)
        elif new_subject and active:
            msg = (
                f'decide refused: --new-subject, but {key} already has active row(s) '
                f'{", ".join(f"D{n}" for n in active)}.\nDoor: read {page} and cite them'
            )
            raise TaskRefused(msg)
        if missing := [f'D{n}' for n in active if f'D{n}' not in cited]:
            listed = ', '.join(f'D{n}' for n in active)
            msg = (
                f'decide refused: subject {key} has active row(s) {listed}; a new row cites each by id '
                f'(uncited: {", ".join(missing)}).\nDoor: read {page.replace("<subject>", key)}, then '
                f'--supersedes {missing[0]} (replaces it), --cites {missing[0]} (keeps it) or --retracts {missing[0]}'
            )
            raise TaskRefused(msg)
    authority_wall(journal, f'D{journal.next_d}', authority, (*supersedes, *retracts))
    return tuple(added)

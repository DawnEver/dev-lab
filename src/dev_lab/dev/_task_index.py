"""THE LEDGER INDEX: every decision of a task and the clauses its text holds, as TOML (D280 (4)).

``python -m dev_lab.dev.task index [<slug>] [--out <toml>]``. One rule writes every line, and it is the journal's
citation grammar (:func:`dev_lab.dev.taskjournal.clauses`), so a consumer that cites ``D<n> <clause>`` reads its
citations with the same :data:`~dev_lab.dev.taskjournal.CITATION` and checks them against this index. The journal is
read STRICTLY: an id minted twice is refused with its renumbering door. With ``--out`` the file is rewritten, and a
decision the previous index lists that the ledger no longer holds, or holds under another date (renumbered), is
refused by name before anything is written. The ``[decisions]`` table is fenced ``spelling-off`` / ``spelling-on``:
it quotes the ledger text verbatim.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev._task_record import archived
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['index']

SPELLING_OFF: Final = '# spelling-off -- the ledger text is quoted verbatim'
SPELLING_ON: Final = '# spelling-on'
#: One index line as :func:`_line` writes it; what a previous index is read back by.
_INDEXED: Final = re.compile(r'^(D\d+) = \{ date = "(\d{4}-\d\d-\d\d)", clauses = .*\}$')


def _header(slug: str) -> list[str]:
    return [
        f'# The decisions of task {slug} and the clauses each decision text holds, by the journal citation grammar',
        '# (dev_lab.dev.taskjournal.CITATION): every part of a parenthetical comma list, and every named item such as',
        '# G4, B2-08 or Q8, an ascending range G1-G3 expanded. Generated, never edited by hand: run',
        f'# python -m dev_lab.dev.task index {slug} --out <this file> when the ledger grows.',
    ]


def _line(n: int, date: str, text: str) -> str:
    marks = json.dumps(taskjournal.clauses(text), ensure_ascii=False)
    return f'D{n} = {{ date = "{date}", clauses = {marks} }}'


def _lost(slug: str, dates: dict[str, str], indexed: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for decision, date in indexed.items():
        if decision not in dates:
            problems.append(f'{decision} is indexed but the {slug} ledger has no {decision} (removed)')
        elif dates[decision] != date:
            problems.append(
                f'{decision} is indexed dated {date} but the ledger dates it {dates[decision]} (renumbered)'
            )
    return problems


def index(slug: str, *, out: Path | None = None) -> str:
    """The index of task *slug* (open or archived); with *out*, write it there and say what it counts."""
    folder = ledger() / slug if (ledger() / slug / 'TASK.md').is_file() else archived(slug)
    found = taskjournal.record(folder) if folder is not None else None
    if found is None:
        msg = f'no task {slug} in the ledger or its archive.\nDoor: python -m dev_lab.dev.task list'
        raise TaskRefused(msg)
    decisions = found.journal.decisions
    previous = out.read_text(encoding='utf-8') if out is not None and out.is_file() else ''
    indexed = {m[1]: m[2] for m in map(_INDEXED.match, previous.splitlines()) if m}
    if problems := _lost(slug, {f'D{n}': date for n, date, _ in decisions}, indexed):
        door = (
            f'Door: python -m dev_lab.dev.task show {slug}, then correct the ledger (python -m dev_lab.dev.task '
            'amend) or bring it to the integrator'
        )
        raise TaskRefused('\n'.join([*problems, door]))
    rows = [_line(n, date, text) for n, date, text in decisions]
    text = '\n'.join([*_header(slug), '', '[decisions]', SPELLING_OFF, *rows, SPELLING_ON]) + '\n'
    if out is None:
        return text.rstrip('\n')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding='utf-8', newline='\n')
    new = sum(f'D{n}' not in indexed for n, _, _ in decisions)
    return f'[task] {out.as_posix()}: decisions {len(decisions)} new {new}'

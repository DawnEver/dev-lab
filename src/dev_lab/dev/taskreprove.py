"""EVERY JOURNALED USER RULING, PROVEN AGAIN on the machine that holds its session's transcript (PROPOSED).

``python -m dev_lab.dev.taskreprove [--projects <dir>]...`` reads each decision of the ledger, open and archived tasks,
marked ``(user, <day>, session <id>)``, and looks for its words among what the user typed in that session
(:mod:`dev_lab.dev.taskproof`). It writes nothing: a row whose words are not found is named, for the seat to look at.

Why a second proof: until 2026-12-27 a compaction's summary, which an agent writes, counted as typed, so a row marked
before that day is only as good as a new reading. A transcript stays on the machine that wrote it, so each machine
answers for its own sessions and says how many rows it cannot judge. ``--projects`` names another harness directory of
this machine (``~/.claude/projects``) beside this session's own.

Exit 0: every row judged here is proven. 1: some are not. 2: the ledger could not be read.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple

from lab_commons.log import emit

from dev_lab.dev import taskjournal, taskledger, taskproof
from dev_lab.dev._task_record import ARCHIVE

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ['Row', 'main', 'rows_of', 'unproven']

_MARK: Final = re.compile(r'^\(user, \d{4}-\d{2}-\d{2}, session ([0-9A-Za-z][0-9A-Za-z_-]*)\) ')


class Row(NamedTuple):
    """One marked ruling: its task, its number, the session its marker names and the words it keeps."""

    task: str
    number: int
    session: str
    words: str


def rows_of(root: Path) -> list[Row]:
    """Every ruling of the ledger *root* whose marker names a session, archived tasks included."""
    found: list[Row] = []
    for journal in sorted([*root.glob('*/JOURNAL.md'), *(root / ARCHIVE).glob('*/JOURNAL.md')]):
        for number, _day, text in taskjournal.scan(journal.read_text(encoding='utf-8')).decisions:
            marked, words = _MARK.match(text), taskjournal.words_of(text)
            if marked is not None and words is not None:
                found.append(Row(journal.parent.name, number, marked[1], words))
    return found


def _transcript(session: str, projects: Sequence[Path]) -> Path | None:
    named = (path for folder in projects for path in folder.glob(f'*/{session}.jsonl'))
    return taskproof.transcript_of(session) or next(named, None)


def unproven(rows: Sequence[Row], projects: Sequence[Path] = ()) -> tuple[list[Row], int, int]:
    """The rows whose words their session's transcript does not hold as typed; how many were judged; how many not."""
    by_session: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        by_session[row.session].append(row)
    failed: list[Row] = []
    judged = 0
    for session, mine in by_session.items():
        if (transcript := _transcript(session, projects)) is None:
            continue
        judged += len(mine)
        said = taskproof.typed_texts(transcript, session)
        failed += [row for row in mine if not taskproof.any_holds(said, row.words)]
    return failed, judged, len(rows) - judged


def main(argv: Sequence[str] | None = None) -> int:
    """Name each ruling this machine can judge and not prove; the counts last."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.taskreprove', description=(__doc__ or '').split('\n')[0]
    )
    parser.add_argument('--projects', action='append', type=Path, default=[], help='another harness projects directory')
    args = parser.parse_args(argv)
    try:
        rows = rows_of(taskledger.ledger())
    except (LookupError, OSError) as unread:
        emit(f'taskreprove: the ledger cannot be read: {unread}', err=True)
        return 2
    failed, judged, away = unproven(rows, args.projects)
    for row in failed:
        emit(
            f'{row.task} D{row.number}: session {row.session} holds no prompt the user typed with its words '
            f'"{row.words}". Door: show the user the row; it is no consent until they say it again and `python -m '
            f'dev_lab.dev.task --task {row.task} decide "<text>" --reason "<their words>" --supersedes D{row.number}` '
            'records that'
        )
    emit(
        f'taskreprove: {judged - len(failed)} of {judged} rulings proven here, {len(failed)} not; {away} have their '
        'transcript on another machine, which runs the same command'
    )
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

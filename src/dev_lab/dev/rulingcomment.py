"""A RULING IS JOURNALED BEFORE IT IS POSTED: the forge door's two walls on ``forge issue comment`` (design 4.2, M4).

* ``BROADCAST-FROM-JOURNAL`` -- a task's broadcast issue (its ``TASK.md`` ``broadcast: <n>``, v1's #10) is GENERATED
  from the journal by ``task decide --broadcast`` (:mod:`dev_lab.dev._task_broadcast`); a hand comment on it is a
  ruling the journal does not hold (D314). There is no ``forge issue edit``, and every other forge client is already
  refused (``FORGE-WRITE-VIA-*``), so the door is the one place a hand post can be stopped.
* ``RELAY-IS-NOT-DONE`` -- a comment that states a ruling (``ruling:``, ``RULED``) citing no journaled ``D<n>``, or
  that cites a ``D<n>`` no journal holds, relays a ruling nobody recorded ("relayed and treated as done"). The door
  is the same: decide first, then cite the minted ``D<n>``. Closing an issue on a relay alone is
  ``forge task verify --close``'s to refuse; this wall covers the comment.

Which tasks are read: the task of the checkout's branch (``pr/<task>/<feature>``), else every OPEN task of the global
ledger -- a main checkout on its integration branch names no task, and the integrator posts from there. Issue numbers
are per repository while ``broadcast:`` names only a number: assumption, one broadcast issue per family, so a
number declared by an open task is that issue wherever the comment goes. A ledger that cannot be read admits.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal, taskledger

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.taskjournal import Record

__all__ = ['BROADCAST_FROM_JOURNAL', 'RELAY_IS_NOT_DONE', 'comment_refusal', 'tasks_for']

BROADCAST_FROM_JOURNAL: Final = 'BROADCAST-FROM-JOURNAL'
RELAY_IS_NOT_DONE: Final = 'RELAY-IS-NOT-DONE'
_DECIDE: Final = 'python -m dev_lab.dev.task decide "<text>" --broadcast'
#: The ruling grammar: a comment that announces a ruling.
_RULING: Final = re.compile(r'(?i:\bruling:)|\bRULED\b')
_CITED: Final = re.compile(r'\bD(\d+)\b')


def tasks_for(root: Path) -> tuple[Record, ...]:
    """The tasks a comment from *root* answers to: its branch's task, else every open task; ``()`` unreadable."""
    try:
        tasks = taskledger.ledger()
        task = taskledger.task_of(root)
        folders = [tasks / taskledger.slug_of(task)] if task else sorted(tasks.iterdir())
        found = (taskjournal.record(folder, strict=False) for folder in folders if folder.is_dir())
        return tuple(one for one in found if one is not None and one.status == 'open')
    except OSError:
        return ()
    except ValueError:  # a branch naming a task the ledger does not hold open
        return ()
    except RuntimeError:  # no ledger resolves
        return ()


def _details(rule: str) -> str:
    return f'details: docs-src/dev/refusals.md#{rule.lower()} (dev-lab)'


def comment_refusal(number: int, body: str, tasks: tuple[Record, ...]) -> str | None:
    """Why a hand comment *body* on issue *number* is refused, given the *tasks* it answers to; ``None`` admits."""
    for task in tasks:
        if task.fields.get('broadcast', '').lstrip('#') == str(number):
            return (
                f'{BROADCAST_FROM_JOURNAL}: #{number} is generated from the {task.slug} journal (D314), so a hand '
                f'comment there is a ruling the journal does not hold. Door: {_DECIDE}\n'
                f'{_details(BROADCAST_FROM_JOURNAL)}'
            )
    if not tasks:
        return None
    held = {n for task in tasks for n, _, _ in task.journal.decisions}
    cited = {int(n) for n in _CITED.findall(body)}
    missing = sorted(cited - held)
    if not missing and not (_RULING.search(body) and not cited):
        return None
    said = f'cites {", ".join(f"D{n}" for n in missing)}, which no journal holds' if missing else 'cites no D<n>'
    return (
        f'{RELAY_IS_NOT_DONE}: this comment states a ruling the journal does not hold ({said}). Door: {_DECIDE} '
        f'first, then cite the D<n> it mints.\n{_details(RELAY_IS_NOT_DONE)}'
    )

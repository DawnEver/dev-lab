"""A RULING IS JOURNALED BEFORE IT IS POSTED: two walls on ``forge issue comment`` (PROPOSED, after v1 D581/D583).

* ``BROADCAST-FROM-JOURNAL`` -- the standing-orders issue (the ONE open issue labeled ``broadcast``, the role a task's
  ``TASK.md`` names as ``broadcast: standing-orders``) is GENERATED from the journal by ``task decide --broadcast``
  (:mod:`dev_lab.dev._task_broadcast`); a hand comment on it is a ruling the journal does not hold (v1 D581: every
  user ruling is journaled with ``task decide --broadcast``; no seat hand-relays rulings). The issue is known by its
  label, so it is read from the forge (D583), never from a number in ``TASK.md``.
* ``RELAY-IS-NOT-DONE`` -- a comment that states a ruling (``ruling:``, ``RULED``) citing no ``D<n>``, or citing a
  ``D<n>`` no journal holds, relays a ruling nobody recorded. The door is the same: decide first, then cite the
  ``D<n>`` it mints. A fenced code block is data and is not read.

Every other forge client is already refused (``FORGE-WRITE-VIA-*``), so the forge door is the one place a hand post is
stopped. The journals read are EVERY task's, open or closed: a ruling of another task is cited as well as one's own
(``task rulings`` prints them all), and a review citing one was refused as unjournaled (2026-12-22). An unreadable
ledger, or labels the forge cannot say, admits: the comment itself then meets the same forge and says why.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal, taskledger
from dev_lab.dev._task_broadcast import ROLES
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_lab.dev.forge import Transport
    from dev_lab.dev.taskjournal import Record

__all__ = ['BROADCAST_FROM_JOURNAL', 'RELAY_IS_NOT_DONE', 'comment_refusal', 'door_refusal', 'labels_of', 'tasks_for']

BROADCAST_FROM_JOURNAL: Final = 'BROADCAST-FROM-JOURNAL'
RELAY_IS_NOT_DONE: Final = 'RELAY-IS-NOT-DONE'
_DECIDE: Final = 'python -m dev_lab.dev.task decide "<text>" --broadcast'
#: A comment that announces a ruling.
_RULING: Final = re.compile(r'(?i:\bruling:)|\bRULED\b')
_CITED: Final = re.compile(r'\bD(\d+)\b')
#: A fenced code block, closed by its own fence or by the end: data and output, where nobody states or cites a ruling.
_FENCED: Final = re.compile(r'^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)', re.MULTILINE | re.DOTALL)


def tasks_for() -> tuple[Record, ...]:
    """Every task of the global ledger, whose journals together say what was ruled; ``()`` when it is unreadable."""
    try:
        tasks = taskledger.ledger()
        found = (taskjournal.record(folder, strict=False) for folder in sorted(tasks.iterdir()) if folder.is_dir())
        return tuple(one for one in found if one is not None)
    except OSError, ValueError, LookupError:  # no ledger
        return ()


def _details(rule: str) -> str:
    return f'details: docs-src/dev/refusals.md#{rule.lower()} (dev-lab)'


def comment_refusal(number: int, body: str, labels: Iterable[str], tasks: tuple[Record, ...]) -> str | None:
    """Why a hand comment *body* on issue *number* (carrying *labels*) is refused, given *tasks*; ``None`` admits."""
    if role := sorted(set(ROLES.values()) & set(labels)):
        return (
            f'{BROADCAST_FROM_JOURNAL}: #{number} carries `{role[0]}`, the standing orders generated from the task '
            f'journal, so a hand comment there is a ruling the journal does not hold. Door: {_DECIDE}\n'
            f'{_details(BROADCAST_FROM_JOURNAL)}'
        )
    if not tasks:
        return None
    held = {n for task in tasks for n, _, _ in task.journal.decisions}
    said_in = _FENCED.sub('', body)
    cited = {int(n) for n in _CITED.findall(said_in)}
    missing = sorted(cited - held)
    if not missing and not (_RULING.search(said_in) and not cited):
        return None
    said = f'cites {", ".join(f"D{n}" for n in missing)}, which no journal holds' if missing else 'cites no D<n>'
    return (
        f'{RELAY_IS_NOT_DONE}: this comment states a ruling the journal does not hold ({said}). Door: {_DECIDE} '
        f'first, then cite the D<n> it mints.\n{_details(RELAY_IS_NOT_DONE)}'
    )


def labels_of(
    root: Path, number: int, *, repo: str, env: Mapping[str, str] | None, transport: Transport
) -> tuple[str, ...]:
    """The labels on issue *number*; ``()`` when the forge cannot say (the comment itself then says why)."""
    try:
        return client_for(root, env=env, transport=transport, repo=repo).issue_view(number).labels
    except ForgeCallFailed, BudgetSpent, OSError, KeyError, TypeError, ValueError:
        return ()


def door_refusal(
    root: Path, number: int, body: str, *, repo: str, env: Mapping[str, str] | None, transport: Transport
) -> str | None:
    """The forge door's question: why ``forge issue comment`` from *root* is refused; ``None`` admits."""
    labels = labels_of(root, number, repo=repo, env=env, transport=transport)
    return comment_refusal(number, body, labels, tasks_for())


# ORIGINAL: 2026-12-14, BROADCAST-FROM-JOURNAL and RELAY-IS-NOT-DONE (from pr/toolchain/broadcast-relay-rows)
__provenance__ = ('original',)

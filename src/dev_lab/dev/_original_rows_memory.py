"""THE ORIGINAL `dev_lab.dev` MODULES OF MEMORY AND REM -- DATA, one name per module.

The memory half of the `original` registry, with rem's other kept duty, the task ledger (`_original_rows.py` holds
the rest; split by responsibility at the module-size band, 2026-11-13; the ledger rows moved here 2026-12-03).
READ AS SOURCE by `dev_lab.dev._provenance.provenance_rows`, never imported.
"""

from __future__ import annotations

from typing import Final

__all__ = ['ORIGINAL_MODULES']

ORIGINAL_MODULES: Final[tuple[str, ...]] = (
    # ORIGINAL: the judge the engine asks before a rem task-journal append is written (dev-lab#419).
    'journaldoor',
    'memoryadds',  # memory is added to, never edited, new here
    'memoryentry',  # one memory entry's text judged, split from memoryadds (module-size band)
    'memory',  # memory written and searched by one door, rem's kept duty (user ruling 2026-11-23)
    'remretired',  # rem's leftovers refused, its repo migration and machine uninstall (2026-11-23)
    'ledgerguard',  # rem's task guard, kept as dev-lab's ledger guard (2026-11-23)
    # ORIGINAL (2026-11-05): a task's key bundle moved whole -- no consumer named a task's secret or set one on a
    # forge; each box stored provider keys by hand.
    'taskkeys',
    # ORIGINAL: no gate read a task ledger; the opt-in task-bound row (user ruling 2026-11-14) is new.
    'taskgate',
    # ORIGINAL: the one reader of the global task ledger and of the task a branch names (user ruling 2026-11-23).
    'taskledger',
    'task',  # the task door, the ledger's one writer (rem's task CLI retired, 2026-11-23), new here
    'taskclaim',  # the claim: one branch, one PR, one owner at a time (user design 2026-11-29), new here
    'taskremind',  # the claim's end-of-turn push reminder, a light Stop row (2026-11-29), new here
    'taskjournal',  # a task's record read: the journal grammar and the union-duplicate reader, new here
    'taskauthority',  # the user's grant to open/close a task, from their own prompt only, new here
    'taskproof',  # the grant's transcript proof, split from taskauthority (module-size band, 2026-12-04), new here
    'taskgrantstore',  # the authority store, split from taskauthority (module-size band, 2026-12-04), new here
    'taskdecider',  # the decider seat, split from taskauthority (module-size band, 2026-12-04), new here
    'taskbatch',  # several task decisions under one user approval, and the seat field (D426/D427, #1311), new here
    'taskmigrate',  # the one-time move of a checkout's retired task store into the ledger, new here
    'taskreprove',  # ORIGINAL: 2026-12-27, a user ruling proven again where its transcript is
    'taskpublish',  # ORIGINAL: 2026-11-27, the ledger pushes its own write (v1 FAM-15), new here
)

"""How a stopped ``forge issue|pr`` verb is said: the cause, the forge's last answer, and a refused create's door.

Split from :mod:`dev_lab.dev.forgecli` along its seam: that module routes a verb, this one answers for it once
it stopped.
"""

from __future__ import annotations

import argparse

from lab_commons.log import emit

from dev_lab.dev import boardroll, forgepr, issuetracked
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed
from dev_lab.dev.forgelabels import LabelMissing
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.forgework import AttachRefused


def stopped_said(args: argparse.Namespace, stopped: BaseException) -> int:
    """Say why the verb stopped and return 1; a ``pr create`` that opened nothing also names its door.

    An answer that is no record (a ``KeyError``/``TypeError``/``ValueError`` reading it) is said only for
    ``pr create``; on any other verb it is raised as it was. A ``SystemExit`` of 0 under ``pr create`` is a
    refusal too: measured 2026-12-01 (a consumer, Gitea), the verb exited 0 with no output and no PR, and exit 0
    is the one code a caller reads as "opened".
    """
    creating = (args.noun, args.verb) == ('pr', 'create')
    if isinstance(stopped, SystemExit):
        if not creating or stopped.code not in {0, None}:
            raise stopped
        stopped = RuntimeError(f'a step under the verb ended it with exit {stopped.code} and said nothing')
    answered = isinstance(
        stopped,
        (
            ForgeCallFailed,
            AttachRefused,
            BudgetSpent,
            LabelMissing,
            ListingIncomplete,
            issuetracked.TrackedRefused,
            boardroll.BoardRefused,
        ),
    )
    if not answered and not creating:
        raise stopped
    if answered:
        emit(f'[forge] {stopped}', err=True)
    if isinstance(stopped, ForgeCallFailed) and stopped.report.attempts:
        emit(stopped.report.attempts[-1].output, err=True)
    if creating:
        emit(forgepr.create_refused(args.head, args.base, stopped), err=True)
    return 1

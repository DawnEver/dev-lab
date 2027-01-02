"""THE CURRENT MERGE BATCH GOES FIRST, by what it is and not by a label put on each one.

User rulings 2027-01-02 (toolchain D320, integrator D295). The integrator folds the tasks' heads into one pull request:
the integration branch's next tip, and every head in it waits on its verdict. Pull requests are served oldest first,
and the batch is the youngest of them, so it was claimed last, and then waited for cores that other heads' queued
tasks held. ONE batch is preferred at a time, the OLDEST open one (:func:`current`).

Two readers: the claim order (:func:`rank`: the batch before the other pull requests, behind what the user put first,
integration and the requests) and the seat's cores (:mod:`dev_lab.dev.forgeyield`: while the batch waits, other heads
give back their tasks that have not started). A started task is never touched for it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from lab_commons.compute import model
from lab_commons.compute.model import PR, Candidate, Ranked, Schedule, boost_of

from dev_lab.dev.taskhead import task_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

__all__ = ['current', 'rank']

#: The task whose pull request folds the other tasks' heads together.
_INTEGRATOR: Final = 'integrator'


def current(pulls: Iterable[tuple[int, str]]) -> str:
    """The head branch of the one merge batch preferred now among the open *pulls* ``(number, head)``; ``''`` of none.

    A branch of that name with no pull request (number 0) is a batch being prepared, not one being judged.
    """
    batches = [(number, head) for number, head in pulls if number and task_of(head) == _INTEGRATOR]
    return min(batches)[1] if batches else ''


def rank(
    candidates: Sequence[Candidate],
    schedules: Mapping[str, Schedule],
    now: datetime,
    *,
    cost_h: Mapping[str, float],
    weights: Mapping[str, float] | None = None,
    priority: Callable[[Candidate], bool] = lambda _: False,
) -> tuple[Ranked, ...]:
    """:func:`lab_commons.compute.model.rank`, each repo's current batch lifted before the other pull requests."""
    ranked = model.rank(candidates, schedules, now, cost_h=cost_h, weights=weights, priority=priority)
    heads = {
        (repo, current((one.number, one.ref) for one in candidates if one.repo == repo and one.kind == PR))
        for repo in schedules
    }

    def plain(item: Ranked) -> bool:
        one = item.candidate
        return one.kind == PR and not item.priority and boost_of(one.labels, schedules[one.repo]) <= 0

    lifted = [item for item in ranked if plain(item) and (item.candidate.repo, item.candidate.ref) in heads]
    rest = [item for item in ranked if item not in lifted]
    at = next((n for n, item in enumerate(rest) if plain(item)), len(rest))
    return (*rest[:at], *lifted, *rest[at:])


# ORIGINAL: 2027-01-02, the integrator's batch is claimed and given cores before the heads it folds
__provenance__ = ('original',)

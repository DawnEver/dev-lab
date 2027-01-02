"""THE CURRENT MERGE BATCH GOES FIRST, by what it is and not by a label put on each one.

User rulings 2027-01-02 (toolchain D320, integrator D295). The integrator folds the tasks' heads into one pull request:
the integration branch's next tip, and every head in it waits on its verdict. Pull requests are served oldest first,
and the batch is the youngest of them, so it was claimed last, and then waited for cores that other heads' queued
tasks held. ONE batch is preferred at a time, the OLDEST open one (:func:`current`).

Two readers: the claim order (:func:`rank`: the batch before the other pull requests, behind what the user put first,
integration and the requests) and the seat's cores (:mod:`dev_lab.dev.forgeyield`: while the batch waits, other heads
give back their tasks that have not started). A started task is never touched for it.

A REQUEST THAT WAITED LONG ENOUGH IS NO LONGER LAST ON A SEAT (:func:`seat_order`). Part work keeps a cluster seat, so
a request is considered after every part -- and on a full account some part always waits, so it was never taken:
measured 2027-01-02, five named files unserved for 90 min and counting. Past :data:`REQUEST_WAITS` it goes before the
other pull requests' parts, behind integration, the batch and what the user put first. Its cores stay bounded by the
grant's request cap.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final

from lab_commons.compute import model
from lab_commons.compute.model import INTEGRATION, PR, REQUEST, Candidate, Ranked, Schedule, boost_of

from dev_lab.dev.taskhead import task_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = ['REQUEST_WAITS', 'current', 'overdue', 'rank', 'seat_order']

#: The family's own boosts: what the user attached, whatever values a repository gives it.
_BOOSTS: Final = Schedule()
#: How long a request waits behind part work on a cluster seat before it is overdue.
REQUEST_WAITS: Final = timedelta(hours=1)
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


def overdue(one: Candidate, now: datetime) -> bool:
    """Whether *one* is a request that waited past :data:`REQUEST_WAITS`."""
    return one.kind == REQUEST and now - one.since > REQUEST_WAITS


def seat_order(ranked: Sequence[Ranked], now: datetime) -> list[Ranked]:
    """*ranked* as a cluster seat considers it: every request after every part, an overdue one before the PR parts.

    An overdue request goes behind the current batch, and behind whatever stands before the first plain pull request.
    """
    parts = [item for item in ranked if item.candidate.kind != REQUEST]
    late = [item for item in ranked if overdue(item.candidate, now)]
    young = [item for item in ranked if item.candidate.kind == REQUEST and item not in late]
    batch = current((item.candidate.number, item.candidate.ref) for item in parts if item.candidate.kind == PR)
    ahead = max((at + 1 for at, item in enumerate(parts) if _leads(item, batch)), default=0)
    return [*parts[:ahead], *late, *parts[ahead:], *young]


def _leads(item: Ranked, batch: str) -> bool:
    """Whether *item* goes before an overdue request: integration, the batch, a head somebody put first."""
    one = item.candidate
    return item.priority or one.kind == INTEGRATION or one.ref == batch or boost_of(one.labels, _BOOSTS) > 0


# ORIGINAL: 2027-01-02, the integrator's batch is claimed and given cores before the heads it folds
__provenance__ = ('original',)

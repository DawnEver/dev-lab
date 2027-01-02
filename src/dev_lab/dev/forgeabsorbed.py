"""A TASK HEAD INSIDE AN OPEN ONE: its run is the open head's to make, once it has no request of its own.

A batch is folded into the next by merging it there and closing its pull request, and a task's head into a batch; the
branch stands until that batch lands. Measured 2027-01-01: the run of such a closed batch went on holding cores on two
accounts, and the batch that held its every commit waited behind it for the same parts; two heads of other tasks inside
that batch held twelve tasks more. Supersession had asked only whether the run's OWN branch had moved.

A head with an open pull request is never absorbed: the next batch may be pushed upon it while it is tested, and a task
that merges a batch into its own branch never takes the batch's place.

A NUMBERED HEAD LIVES BY ITS PULL REQUEST (:func:`retired`). ``pr/<task>/integration`` is its task's for good and is
tested with no request open; ``integration-<n>`` is made for one request, so once that is closed nothing of it can
land. Measured 2027-01-02: two such requests were closed and their claims went on holding an account's queue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import taskhead
from dev_lab.dev.fetchedrefs import containing, reached

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping
    from pathlib import Path

    from dev_lab.dev.forgework import PullRequest

__all__ = ['absorbed_by', 'retired', 'unabsorbed']


def absorbed_by(
    root: Path,
    ref: str,
    sha: str,
    *,
    tips: Mapping[str, str],
    pulls: Callable[[], Iterable[PullRequest]],
    integration: str,
) -> str:
    """The tip of an open task head that contains *sha*; ``''`` when none does or *ref* has its own request.

    *tips* is origin's branches; *pulls* (the open pull requests) is asked only once a task head contains *sha*.
    """
    if taskhead.task_of(ref) is None:
        return ''
    over = {
        head: tips[head]
        for head in containing(root, sha) & tips.keys()
        if tips[head] != sha and taskhead.task_of(head) is not None
    }
    opened = taskhead.open_heads(pulls(), integration) if over else []
    return '' if ref in opened else next((over[head] for head in opened if head in over), '')


def retired(ref: str, pulls: Callable[[], Iterable[PullRequest]], integration: str) -> bool:
    """Whether *ref* is a numbered task head none of the open *pulls* (asked only for one) lands."""
    numbered = taskhead.task_of(ref) is not None and not taskhead.outlives_landing(ref)
    return numbered and ref not in taskhead.open_heads(pulls(), integration)


def unabsorbed(
    root: Path, tips: Mapping[str, str], served: Collection[str], pulls: Iterable[PullRequest], integration: str
) -> list[tuple[str, str]]:
    """``(branch, tip)`` of every task head of *tips* outside *served* that is not retired and no open one contains."""
    pulls = tuple(pulls)
    over = {tips[head] for head in taskhead.open_heads(pulls, integration) if head in tips}
    inside = reached(root, *sorted(over))
    return [
        (branch, sha)
        for branch, sha in sorted(tips.items())
        if branch not in served
        and taskhead.task_of(branch) is not None
        and (branch not in inside or sha in over)
        and not retired(branch, lambda: pulls, integration)
    ]


# ORIGINAL: 2027-01-01, a folded head gives its cores to the open one that holds it
__provenance__ = ('original',)

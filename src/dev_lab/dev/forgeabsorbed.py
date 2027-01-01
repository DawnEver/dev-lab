"""A TASK HEAD INSIDE ANOTHER HEAD OF ITS TASK: its run is the other's to make, once it has no request of its own.

A batch of a task is folded into the next by merging it there and closing its pull request; its branch stands until
the next one lands. Measured 2027-01-01: the run of such a closed batch went on holding cores on two accounts, and the
batch that held its every commit waited behind it for the same parts, because supersession asked only whether the
run's OWN branch had moved. A head with an open pull request is never absorbed: the next batch may be pushed upon it
while it is tested.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import taskhead
from dev_lab.dev.forgecarry import contained

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping
    from pathlib import Path

    from dev_lab.dev.forgework import PullRequest

__all__ = ['absorbed_by', 'unabsorbed']


def absorbed_by(
    root: Path,
    ref: str,
    sha: str,
    *,
    tips: Mapping[str, str],
    pulls: Callable[[], Iterable[PullRequest]],
    integration: str,
) -> str:
    """The tip of the open head of *ref*'s task that contains *sha*; ``''`` when none does or *ref* has its own request.

    *tips* is origin's branches; *pulls* (the open pull requests) is asked only once a head of the task contains *sha*.
    """
    task = taskhead.task_of(ref)
    if task is None:
        return ''
    over = {
        head: tip
        for head, tip in tips.items()
        if head != ref and tip != sha and taskhead.task_of(head) == task and contained(root, sha, tip)
    }
    opened = taskhead.open_heads(pulls(), integration, task) if over else []
    return '' if ref in opened else next((over[head] for head in opened if head in over), '')


def unabsorbed(
    root: Path, tips: Mapping[str, str], served: Collection[str], pulls: Iterable[PullRequest], integration: str
) -> list[tuple[str, str]]:
    """``(branch, tip)`` of every task head of *tips* outside *served* that no open head of its task contains."""
    opened = tuple(pulls)
    return [
        (branch, sha)
        for branch, sha in sorted(tips.items())
        if branch not in served
        and taskhead.task_of(branch) is not None
        and not absorbed_by(root, branch, sha, tips=tips, pulls=lambda: opened, integration=integration)
    ]


# ORIGINAL: 2027-01-01, a folded batch of a task gives its cores to the one that holds it
__provenance__ = ('original',)

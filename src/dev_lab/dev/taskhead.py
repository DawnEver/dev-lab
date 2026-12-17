"""A task's integration head: the head of the task's ONE open PR into the integration branch (PROPOSED).

D558 gives a task ONE integration branch, ``pr/<task>/integration``. A PR the forge closed UNMERGED keeps its head
as it stood (NO-PUSH-ONTO-A-CLOSED-PR), so the task continues on a fresh ``pr/<task>/integration-<n>``. One fact
settles which of those is the task's head, and every reader asks it here (frozen's forum pass, ``pr_heads``, the
closed-PR guard, the open-FIX warning, the forge schedule, the forum):

* the head of the task's ONE open PR into the integration branch whose head is a task integration branch;
* with none open, ``pr/<task>/integration`` -- unless its PR was closed unmerged: then the door opens the first
  ``pr/<task>/integration-<n>`` whose branch has no closed-unmerged PR;
* two open ones are refused, naming both: the task has one PR.

The alternative (not taken): reopen the closed PR. The forge allows a reopen only while its head branch exists, and
the closed head is kept as refused work, so a reopen revives what was refused; a new ``-<n>`` head does not.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_lab.dev.forgework import PullRequest

__all__ = [
    'GLOBS',
    'HeadUnsettled',
    'admitted_heads',
    'default_head',
    'integration_head',
    'next_head',
    'open_heads',
    'task_of',
]

_SLUG: Final = r'[a-z0-9]+(?:-[a-z0-9]+)*'
_HEAD: Final = re.compile(rf'^pr/({_SLUG})/integration(?:-([1-9][0-9]*))?$')
#: The ref globs a task integration branch matches (then confirmed by :func:`task_of`).
GLOBS: Final = ('pr/*/integration', 'pr/*/integration-*')


class HeadUnsettled(LookupError):
    """The task has no single integration head; the message names the cause and the door."""

    @classmethod
    def many(cls, task: str, base: str, heads: list[str]) -> HeadUnsettled:
        """Two or more open integration PRs of *task*, naming each."""
        return cls(
            f'task {task} has {len(heads)} open integration PRs into {base} ({", ".join(heads)}); a task has ONE '
            '(D558). Door: fold one into the other (git merge) and close the folded PR with a comment naming its cause'
        )

    @classmethod
    def closed(cls, task: str, base: str, spent: list[str]) -> HeadUnsettled:
        """No open integration PR and every head in *spent* closed unmerged: the door opens the next -<n>."""
        first, fresh = spent[-1], next_head(task, spent)
        return cls(
            f'task {task} has no open integration PR into {base} and the PRs of {", ".join(spent)} were closed '
            'unmerged. Door: '
            f'continue on a new head -- git branch {fresh} {first}; push it; then '
            f'python -m dev_lab.dev.forge pr create --head {fresh} --base {base}'
        )


def admitted_heads(declared: Iterable[str], machine: Iterable[str]) -> tuple[str, ...]:
    """Every head (a name or a :data:`GLOBS` glob) a ``pr_heads = "integration"`` repo creates or updates on origin.

    Its *declared* long-lived branches (trunk, integration, any other session), each task's integration head and
    its *machine* branches (``pr/relock``, ``derived``): the ONE list the pre-push hook
    (:mod:`dev_lab.dev.sessionbranch`, P6) and the forge's receive-side rule (:mod:`dev_lab.dev.forgeprotect`) read.
    """
    return (*sorted(set(declared)), *GLOBS, *sorted(set(machine)))


def task_of(branch: str) -> str | None:
    """The task whose integration branch *branch* is (``pr/<task>/integration`` or ``-<n>``); ``None`` otherwise."""
    found = _HEAD.match(branch)
    return found[1] if found else None


def default_head(task: str) -> str:
    """The task's first integration branch, its head while no PR says otherwise."""
    return f'pr/{task}/integration'


def next_head(task: str, taken: Iterable[str]) -> str:
    """The first ``pr/<task>/integration-<n>`` above every task integration branch in *taken*."""
    used = [int(m[2] or 1) for b in taken if (m := _HEAD.match(b)) and m[1] == task]
    return f'pr/{task}/integration-{max(used, default=1) + 1}'


def open_heads(pulls: Iterable[PullRequest], base: str, task: str | None = None) -> list[str]:
    """The heads of the open PRs into *base* that are task integration branches (of *task* alone, if given)."""
    return sorted(
        p.head
        for p in pulls
        if p.state == 'open' and p.base == base and (t := task_of(p.head)) and (task is None or t == task)
    )


def integration_head(task: str, pulls: Iterable[PullRequest], base: str, closed: Callable[[str], bool]) -> str:
    """*task*'s integration head among the open *pulls* into *base*; *closed* says a head's PR closed unmerged.

    Raises :class:`HeadUnsettled` naming both heads when two are open, or the first ``-<n>`` no closed PR spent.
    """
    heads = open_heads(pulls, base, task)
    if len(heads) > 1:
        raise HeadUnsettled.many(task, base, heads)
    if heads:
        return heads[0]
    spent: list[str] = []
    while closed(head := next_head(task, spent) if spent else default_head(task)):
        spent.append(head)
    if spent:
        raise HeadUnsettled.closed(task, base, spent)
    return head


__provenance__ = ('original',)

"""A task's integration head: the head of the task's ONE open PR into the integration branch (PROPOSED).

D558 gives a task ONE integration branch, ``pr/<task>/integration``, and D103 makes it the only one: a PR the forge
closed UNMERGED never strands it -- the task continues on the SAME head under a new PR (or the closed one reopened).
One fact settles which branch is the task's head, and every reader asks it here (frozen's forum pass, ``pr_heads``,
the closed-PR guard, the open-FIX warning, the forge schedule, the forum):

* the head of the task's ONE open PR into the integration branch whose head is a task integration branch (an
  ``integration-<n>`` head an earlier door made is still read; no door makes a new one);
* with none open, ``pr/<task>/integration`` -- unless its PR was closed unmerged: then the door opens a new PR on it;
* two open ones are refused, naming both: the task has one PR.

A task's one integration branch OUTLIVES every landing (:func:`outlives_landing`): no merge, landing, fold cleanup or
prune deletes it (O78), only the task's close. An ``integration-<n>`` head is no such branch: once its content landed
it goes like any other head, or each landing would leave one behind for good.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_lab.dev.forgework import PullRequest

__all__ = [
    'GLOBS',
    'LONG_LIVED',
    'HeadUnsettled',
    'admitted_heads',
    'default_head',
    'fold',
    'fold_door',
    'integration_head',
    'integration_leaf',
    'open_heads',
    'outlives_landing',
    'side_task',
    'task_of',
    'task_refs',
]

_SLUG: Final = r'[a-z0-9]+(?:-[a-z0-9]+)*'
#: The last segment of a task integration branch: ``integration``, or ``integration-<n>`` after a closed PR.
_LEAF: Final = r'integration(?:-([1-9][0-9]*))?'
_HEAD: Final = re.compile(rf'^pr/({_SLUG})/{_LEAF}$')
#: Any branch of a task: its lanes ``pr/<task>/<feature>`` and its integration branch.
_OF_TASK: Final = re.compile(rf'^pr/({_SLUG})/')
#: Unfinished work of a task kept safe on origin beside its integration branch: never a pull request's head.
_SIDE: Final = re.compile(rf'^pr/(?![0-9]+/)({_SLUG})/(?!{_LEAF}$){_SLUG}$')
#: The ref globs a task integration branch matches (then confirmed by :func:`task_of`).
GLOBS: Final = ('pr/*/integration', 'pr/*/integration-*')
#: Why a merge, a landing or a prune keeps a task's integration branch (O78, D103, D558).
LONG_LIVED: Final = "a task's integration branch is long-lived (D103)"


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
    def closed(cls, task: str, base: str, head: str) -> HeadUnsettled:
        """No open integration PR and *head*'s PR closed unmerged: the door opens a new PR on that SAME head (D103)."""
        return cls(
            f'task {task} has no open integration PR into {base} and the PR of {head} was closed unmerged; the task '
            f'keeps {head} (D103). Door: open a new PR on it, python -m dev_lab.dev.forge pr create --head {head} '
            f'--base {base}, or reopen the closed one'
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


def side_task(branch: str) -> str | None:
    """The task whose SIDE branch *branch* is (``pr/<task>/<name>``), else ``None``.

    User ruling 2026-12-31: a commit on no remote is a defect, so unfinished work of a task is pushed to a branch of its
    own -- with no pull request and no round -- and deleted once it has joined ``pr/<task>/integration``.
    """
    found = _SIDE.match(branch)
    return found[1] if found else None


def integration_leaf(leaf: str) -> bool:
    """Whether *leaf* is the last segment of a task integration branch (``integration`` or ``integration-<n>``)."""
    return re.fullmatch(_LEAF, leaf) is not None


def fold(branch: str, target: str) -> str:
    """How *branch* is folded into the task integration branch *target* and that is published (D103, D558)."""
    return (
        f'in the worktree of {target} (git switch {target}), git merge {branch}; then '
        f'python -m dev_lab.dev.netverb -- git push origin {target}'
    )


def fold_door(branch: str, target: str) -> str:
    """:func:`fold` said as a refusal's door."""
    return f'Door: {fold(branch, target)}'


def default_head(task: str) -> str:
    """The task's first integration branch, its head while no PR says otherwise."""
    return f'pr/{task}/integration'


def task_refs(branch: str) -> tuple[str, ...]:
    """The integration branch of the task *branch* belongs to, as its local and origin ref; ``()`` for no task's."""
    found = _OF_TASK.match(branch)
    head = default_head(found[1]) if found else ''
    return (f'refs/heads/{head}', f'refs/remotes/origin/{head}') if head else ()


def outlives_landing(branch: str) -> bool:
    """Whether *branch* is a task's ONE integration branch: kept by every merge, landing and prune (O78, D103, D558)."""
    task = task_of(branch)
    return task is not None and branch == default_head(task)


def open_heads(pulls: Iterable[PullRequest], base: str, task: str | None = None) -> list[str]:
    """The heads of the open PRs into *base* that are task integration branches (of *task* alone, if given)."""
    return sorted(
        p.head
        for p in pulls
        if p.state == 'open' and p.base == base and (t := task_of(p.head)) and (task is None or t == task)
    )


def integration_head(task: str, pulls: Iterable[PullRequest], base: str, closed: Callable[[str], bool]) -> str:
    """*task*'s integration head among the open *pulls* into *base*; *closed* says a head's PR closed unmerged.

    Raises :class:`HeadUnsettled` naming both heads when two are open, or the new-PR door when the task's
    ``pr/<task>/integration`` has only a PR closed unmerged.
    """
    heads = open_heads(pulls, base, task)
    if len(heads) > 1:
        raise HeadUnsettled.many(task, base, heads)
    if heads:
        return heads[0]
    if closed(head := default_head(task)):
        raise HeadUnsettled.closed(task, base, head)
    return head


__provenance__ = ('original',)

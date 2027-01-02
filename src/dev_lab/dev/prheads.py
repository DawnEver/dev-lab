"""``[tool.dev_lab.integrator] pr_heads``: which heads ``forge pr create`` and ``pr ready`` accept, per repo.

Under ``pr_heads = "integration"`` -- the family default (user ruling D103; first a consumer ruling, D97: one PR
per task) -- a repo opens or readies a pull request only from its task's integration head
(:mod:`dev_lab.dev.taskhead`: ``pr/<task>/integration`` or ``pr/<task>/integration-<n>``, admitted while no OTHER
open PR heads that task's integration branches) where ``<task>`` is an open task of the ledger; a feature branch
is merged into that branch, never opened as a PR. The one exception set is the repo's DERIVED machine branches
(``derived``) plus the relock bot's ``pr/relock``: each is regenerated whole by its producer and belongs to no task.
The integrator's own PR openers (the train, lanes, ``pr continue``, the task claim) call the client directly and
never pass this door. Only a repo declaring ``pr_heads = "any"`` opens any head.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import landedhead, taskhead, taskmodules
from dev_lab.dev.closedpush import closed_unmerged, git_ancestry
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgepulls import pr_by_head, pr_list
from dev_lab.dev.lanepolicy import IntegrationNotDeclared, load_policy
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from pathlib import Path

    from dev_lab.dev.forgework import PullRequest

__all__ = ['head_refusal', 'task_head']


def head_refusal(
    root: Path,
    head: str,
    *,
    open_tasks: Collection[str] | None = None,
    pulls: Callable[[], Sequence[PullRequest]] | None = None,
) -> str:
    """Why *root* refuses a PR from *head*, or ``''``.

    *open_tasks* defaults to the machine ledger's open slugs; *pulls* (the forge's open PRs) is read only for a
    head that is a task integration branch.
    """
    try:
        policy = load_policy(root)
    except IntegrationNotDeclared:
        return ''  # no integrator table is no family repo (refused by name elsewhere): nothing to narrow
    if policy.pr_heads != 'integration' or head in {RELOCK_BRANCH, *(row.branch for row in policy.derived)}:
        return ''
    task = taskhead.task_of(head)
    named = head.removeprefix('pr/').split('/', 1)[0] if head.startswith('pr/') else ''
    target = taskhead.default_head(named or '<task>')
    tasks = _open_tasks() if open_tasks is None else open_tasks
    if task is not None and task in tasks:
        return _other_open(root, head, task, pulls)
    if task is not None:
        return (
            f'[forge] PRS-TARGET-INTEGRATION: pr REFUSED -- {head}: {task!r} is no open task of the '
            f'ledger, so it opens no PR (pr_heads = "integration"). Door: open the task first '
            f"(python -m dev_lab.dev.task start {task}) or merge this work into an open task's pr/<task>/integration"
        )
    return (
        f'[forge] PRS-TARGET-INTEGRATION: pr REFUSED -- {head} is not a task integration head: '
        f'this repo opens ONE PR per task, from {target} (pr_heads = "integration"). '
        f'Door: merge this branch into {target} and '
        f"open/update that task's one PR -- in its worktree (git switch {target} elsewhere): "
        f'git merge {head}; python -m dev_lab.dev.netverb -- git push origin {target}; then '
        f'python -m dev_lab.dev.forge pr create --head {target} (or pr ready on its PR) if it has none yet'
    )


def _other_open(root: Path, head: str, task: str, pulls: Callable[[], Sequence[PullRequest]] | None) -> str:
    """The refusal when another open PR already heads *task*'s integration branches (D558: one PR per task)."""
    base = load_policy(root).integration
    listed = pr_list(client_for(root)) if pulls is None else pulls()
    others = [h for h in taskhead.open_heads(listed, base, task) if h != head]
    if not others:
        return ''
    return (
        f'[forge] PRS-TARGET-INTEGRATION: pr REFUSED -- {head}: task {task} already has its '
        f'one open integration PR from {", ".join(others)} (D558)\n'
        f'Door: where {others[0]} is checked out, '
        f'git merge {head}; python -m dev_lab.dev.netverb -- git push origin {others[0]}; its PR carries the work'
    )


def task_head(root: Path, task: str) -> str:
    """*task*'s integration head as the forge reads it now (raises :class:`dev_lab.dev.taskhead.HeadUnsettled`)."""
    client, policy = client_for(root), load_policy(root)
    base, ancestry = policy.integration, git_ancestry(root)

    def closed(head: str) -> bool:
        """Closed unmerged and NOT landed: a landed head continues (:mod:`dev_lab.dev.landedhead`, D103/D558)."""
        pull = closed_unmerged(pr_by_head(client, head, base))
        return pull is not None and not landedhead.landed_into(head, pull.head_sha, (base, policy.trunk), ancestry)

    return taskhead.integration_head(task, pr_list(client), base, closed)


def _open_tasks() -> list[str]:
    """The ledger's open task slugs; ``[]`` where no ledger resolves (every integration head then refused)."""
    try:
        return taskmodules.open_slugs(ledger())
    except LookupError, OSError:
        return []


__provenance__ = ('original',)

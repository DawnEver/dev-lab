"""``[tool.dev_lab.integrator] pr_heads``: which heads ``forge pr create`` and ``pr ready`` accept, per repo.

A repo declaring ``pr_heads = "integration"`` (a consumer ruling, D97: one PR per task) opens or readies a
pull request only from ``pr/<task>/integration`` where ``<task>`` is an open task of the ledger; a feature branch
is merged into that branch, never opened as a PR. The one exception set is the repo's DERIVED machine branches
(``derived``) plus the relock bot's ``pr/relock``: each is regenerated whole by its producer and belongs to no task.
The integrator's own PR openers (the train, lanes, ``pr continue``, the task claim) call the client directly and
never pass this door. A repo declaring nothing (``"any"``) opens any head, as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskmodules
from dev_lab.dev.lanepolicy import IntegrationNotDeclared, load_policy
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

__all__ = ['head_refusal']

_SUFFIX: Final = '/integration'


def head_refusal(root: Path, head: str, *, open_tasks: Collection[str] | None = None) -> str:
    """Why *root* refuses a PR from *head*, or ``''``; *open_tasks* defaults to the machine ledger's open slugs."""
    try:
        policy = load_policy(root)
    except IntegrationNotDeclared:
        return ''  # a checkout declaring no integrator table declares no pr_heads: the default, any head
    if policy.pr_heads != 'integration' or head in {RELOCK_BRANCH, *(row.branch for row in policy.derived)}:
        return ''
    task = head.removeprefix('pr/').split('/', 1)[0] if head.startswith('pr/') else ''
    tasks = _open_tasks() if open_tasks is None else open_tasks
    target = f'pr/{task or "<task>"}{_SUFFIX}'
    if head == target and task in tasks:
        return ''
    if head == target:
        return (
            f'[forge] pr REFUSED -- {head}: {task!r} is no open task of the ledger, so it opens no PR '
            f'(pr_heads = "integration", PRS-TARGET-INTEGRATION). Door: open the task first '
            f"(python -m dev_lab.dev.task start {task}) or merge this work into an open task's pr/<task>{_SUFFIX}"
        )
    return (
        f'[forge] pr REFUSED -- {head} is not a task integration head: this repo opens ONE PR per task, from '
        f'{target} (pr_heads = "integration", PRS-TARGET-INTEGRATION). Door: merge this branch into {target} and '
        f"open/update that task's one PR -- in its worktree (git switch {target} elsewhere): "
        f'git merge {head}; python -m dev_lab.dev.netverb -- git push origin {target}; then '
        f'python -m dev_lab.dev.forge pr create --head {target} (or pr ready on its PR) if it has none yet'
    )


def _open_tasks() -> list[str]:
    """The ledger's open task slugs; ``[]`` where no ledger resolves (every integration head then refused)."""
    try:
        return taskmodules.open_slugs(ledger())
    except LookupError, OSError:
        return []


__provenance__ = ('original',)

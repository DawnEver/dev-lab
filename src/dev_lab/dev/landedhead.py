"""A task head whose closed PR LANDED continues: the landing, not the PR button, says it merged (D103/D104/D558).

A break-glass landing merges a task's ``pr/<task>/integration`` outside the forge's PR button, so the forge marks
that PR closed, not merged. The head commit is nonetheless in the trunk or the integration branch: the work landed,
and ONE-BRANCH-PER-SESSION keeps the task iterating on the same branch. So a closed PR whose head commit is an
ancestor of ``origin/<integration>`` or ``origin/<trunk>`` counts as LANDED for a task integration head: a push onto
it is admitted and its next PR opens from it, never a fresh ``-<n>`` head. A closed PR whose head is on neither
keeps its refusal (that work never landed, NO-PUSH-ONTO-A-CLOSED-PR).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import taskhead

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

__all__ = ['landed_into', 'note']

_ORIGIN = 'origin/'


def landed_into(
    branch: str, head_sha: str, targets: Iterable[str], is_ancestor: Callable[[str, str], bool | None]
) -> str:
    """The first of *targets* whose origin tip holds *head_sha*, when *branch* is a task integration head; else ``''``.

    *is_ancestor* (old, new) answers whether commit *old* is *new* or an ancestor of it.
    """
    if not head_sha or taskhead.task_of(branch) is None:
        return ''
    return next((t for t in targets if t and is_ancestor(head_sha, f'{_ORIGIN}{t}') is True), '')


def note(rule: str, number: int, branch: str, into: str, base: str) -> str:
    """The line said when a landed task head's push passes: why it passes and where its next PR opens."""
    return (
        f'  {rule}: PR #{number} of {branch} is closed, but its head is on {_ORIGIN}{into}: it LANDED (a landing '
        f'outside the PR button), so {branch} continues (D103/D558). Its next PR opens from the same branch: '
        f'`python -m dev_lab.dev.forge pr create --head {branch} --base {base}`'
    )


# ORIGINAL: 2026-12-14, a task head whose PR a break-glass landing closed continues (D103/D104/D558)
__provenance__ = ('original',)

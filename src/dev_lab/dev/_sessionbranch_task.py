"""``PUSHED-HEAD-CARRIES-ITS-TASK`` (P7) of :mod:`dev_lab.dev.sessionbranch`: an agent's task head names an open task.

The head names its task as ``<task>/<feature>`` under the branch set's task namespace, the task OPEN in the
machine's ledger; a new head on the umbrella task names the module tasks; a task with a public alias is pushed under
the alias on a public remote and under its slug on a private one. It owns the rule's id and the machine
branches it never judges; :mod:`dev_lab.dev.sessionbranch` re-exports both.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskmodules
from dev_lab.dev.native_session import session_of
from dev_lab.dev.privatemarkers import repo_is_private
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.taskledger import DOOR, LedgerUnresolvedError, alias_of, ledger, slug_named, task_in

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_lab.dev.branchset import BranchSet

__all__ = ['MACHINE_BRANCHES', 'P7', 'off_task']

P7: Final = 'PUSHED-HEAD-CARRIES-ITS-TASK'
#: The branches the forge's own pushers publish from a detached tip or a sha (relock): the ONLY
#: targets a source naming no branch may land on.
MACHINE_BRANCHES: Final = frozenset({RELOCK_BRANCH})


def off_task(root: Path, declared: BranchSet, branch: str, env: Mapping[str, str], *, new: bool = False) -> list[str]:
    """P7 for a create or update of *branch* by the agent session *env* names: a task head names an OPEN task.

    A *new* head (none on origin) on the umbrella task is refused naming the module tasks
    (:func:`dev_lab.dev.taskmodules.umbrella_refusal`); a head already on origin is exempt. A machine branch
    (:data:`MACHINE_BRANCHES`, the rolling relock) is no task head: the lock refusals send a relock there.
    """
    namespace = declared.task_namespace
    try:
        judged = (
            bool(namespace)
            and branch.startswith(namespace)
            and branch not in MACHINE_BRANCHES
            and bool(session_of(env))
        )
    except ValueError as unread:
        return [f'{P7}: {branch} is a task head and this agent session cannot be read: {unread}']
    if not judged:
        return []
    name, _, feature = branch[len(namespace) :].partition('/')
    if not feature:
        return [
            (
                f'{P7}: a pushed head carries its task ({declared.task_heads}), one feature per PR, and {branch} '
                f'names none.\nDoor: {DOOR}; then push it as {declared.task_head("<task>", name or "<feature>")}.'
            )
        ]
    try:
        tasks = ledger()
        slug = slug_named(tasks, name)
        task_in(tasks, slug)
    except LedgerUnresolvedError as unresolved:
        return [f'{P7}: {branch} names task {name}, and the task ledger cannot be read: {unresolved}']
    except ValueError as closed:
        return [f'{P7}: {branch} names task {name}, which the task ledger does not hold open: {closed}.\nDoor: {DOOR}.']
    found = _alias_refusal(root, declared, branch, slug=slug, feature=feature)
    if found is None and new:
        found = taskmodules.umbrella_refusal(tasks, slug, feature)
    return [] if found is None else [f'{P7}: {found}']


def _alias_refusal(root: Path, declared: BranchSet, branch: str, *, slug: str, feature: str) -> str | None:
    """Why *branch* (a head of task *slug*) spells its task wrongly for *root*'s remote, else ``None``.

    A task with a public alias is pushed under the alias on a public remote and under its slug on a private one.
    """
    alias = alias_of(ledger(), slug)
    if alias is None:
        return None
    private, why = repo_is_private(root)
    want, where = (slug, 'private') if private else (alias, f'public{f" ({why})" if why else ""}')
    if branch == declared.task_head(want, feature):
        return None
    return (
        f'{branch} names task {slug}, which declares the public alias {alias}, and this remote is {where}: '
        f'its heads here carry {want}.\nDoor: push it as {declared.task_head(want, feature)} '
        f'(`git branch -m {branch} {declared.task_head(want, feature)}`).'
    )

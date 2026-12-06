"""A SESSION COMMITS UNDER ITS TASK: a repo declaring it refuses an agent push from a branch naming no open task.

User ruling 2026-11-14 (a pilot in one very large repo; opt-in, never a family default): in a repo declaring
``[tool.dev_lab.task] required = true``, a native agent session publishes work only from a branch
``pr/<slug>/<feature>`` of a task OPEN in the machine's one task ledger. A human push is not judged.

THE BRANCH IS THE TASK (user ruling 2026-11-23): there is no binding store; the checkout's HEAD names the task
(:func:`dev_lab.dev.taskledger.task_of`) and the ledger (:func:`dev_lab.dev.taskledger.ledger`) judges it open. This
gate is the GIT side, run at commit-msg AND pre-push: rem's PreToolUse guard exists only under Claude Code, so the
git side is the backstop that holds for Codex, Antigravity or any agent (2026-11-20; sessions read by
:mod:`dev_lab.dev.native_session`). WHICH heads an agent session pushes is judged in every repo, not only a required
one: ``PUSHED-HEAD-CARRIES-ITS-TASK`` in the ``session-branch`` row (:mod:`dev_lab.dev.sessionbranch`).

The journal (JOURNAL.md) is appended to only through the task door, :mod:`dev_lab.dev.task`.

* :func:`refusal` -- the ``task-bound-commit`` commit-msg and ``task-bound`` pre-push rows (``githooks/base.toml``);
  it reads files only, no rem CLI.
* :func:`record` -- ``forge pr create`` / ``forge issue create`` append the opened URL to the branch's task journal
  (:func:`dev_lab.dev.task.append`, a ``log`` line), so the task names its own PRs and issues.
* :func:`task_prs` -- the PR numbers a task's journal names: what ``forge watch --task <slug>`` watches.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, Protocol

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import taskledger
from dev_lab.dev.family import declared_table
from dev_lab.dev.native_session import session_of
from dev_lab.dev.refspec import PushedRef, pushed_refs
from dev_lab.dev.taskledger import slug_of

__all__ = [
    'COMMIT_HOOK_ID',
    'HOOK_ID',
    'RULE',
    'TaskUnreadable',
    'main',
    'record',
    'refusal',
    'required',
    'task_prs',
    'watch_argv',
]

RULE: Final = 'SESSION-COMMITS-UNDER-ITS-TASK'
#: The id this guard runs under in ``githooks/base.toml``.
HOOK_ID: Final = 'task-bound'
COMMIT_HOOK_ID: Final = 'task-bound-commit'
_TABLE: Final = 'task'
_OPENED: Final = re.compile(r'(?:pr|issue) opened: (\S+)')
#: A claim commit's ``rev-list --parents`` line: the commit itself and its one parent.
_ITSELF_AND_ONE_PARENT: Final = 2
_PULL: Final = re.compile(r'/pulls?/(\d+)\b')


class TaskUnreadable(RuntimeError):
    """A task's journal cannot be read here."""


def required(root: Path) -> bool:
    """Whether *root*'s pyproject declares ``[tool.dev_lab.task] required = true``."""
    try:
        data = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return False
    table = declared_table(data, _TABLE, {})
    return isinstance(table, dict) and table.get('required') is True


def _off_task(root: Path, branch: str | None) -> str | None:
    """Why *branch* (the checkout's, or a pushed head) names no open task: none, or one the ledger holds not open."""
    try:
        task = taskledger.task_on(root, branch)
    except taskledger.LedgerUnresolvedError as unresolved:
        return f'{RULE}: {branch} names a task, and the task ledger cannot be read: {unresolved}'
    except ValueError as closed:
        return f'{RULE}: {branch} names a task the task ledger does not hold open: {closed}.\nDoor: {taskledger.DOOR}.'
    if task is None:
        return (
            f'{RULE}: this repo requires every agent session to work on a task branch, and '
            f'{branch or "a detached HEAD"} is none.\nDoor: {taskledger.DOOR}.'
        )
    return None


def _head(ref: PushedRef) -> str | None:
    """The branch *ref* pushes to, or ``None`` for a tag or another non-branch ref."""
    prefix = 'refs/heads/'
    return ref.remote_ref[len(prefix) :] if ref.remote_ref.startswith(prefix) else None


def refusal(root: Path, *, env: Mapping[str, str], pushed: Sequence[PushedRef] = ()) -> str | None:
    """Why an agent's push (or ``forge sync`` commit) in *root* is refused, or ``None``.

    Judged only in a required repo, for a native agent session: *root*'s branch names no task open in the ledger.
    A push whose every ref line (*pushed*) is a deletion publishes no work, so no task is asked of it -- a consumer
    measured ``branchprune delete`` of a landed branch refused here from integrate/main (2026-12-01); the
    ``lossless-delete`` row judges a deletion. Nor is it asked of a CLAIM (:mod:`dev_lab.dev.taskclaim`): a push
    creating a branch at one commit that changes no file, made by the checkout running ``task start`` BEFORE the
    task's worktree exists (dev-lab #1472: a fresh worktree of a native repo has no venv for the push gates).
    ``session-branch`` (P7) still judges that the head names an open task.

    A push is judged by the heads it PUBLISHES, not the checkout it runs from: when every ref carrying work is a
    task head (``pr/<slug>/<feature>``), each must name a task the ledger holds open and the checkout's own branch
    is not asked. The catch-up merge of ``forge pr breakglass`` and landing (:mod:`dev_lab.dev.prcatchup`) runs in
    an integrator checkout on the integration branch and pushes the PR's own ``pr/<task>/...`` head; judging the
    checkout refused it with a wrong door (a consumer, 2026-12-05). A commit (no *pushed*) still judges the checkout.
    """
    if pushed and all(ref.deleted for ref in pushed):
        return None
    try:
        judged = required(root) and bool(session_of(env))
    except ValueError as unread:
        return f'{RULE}: this repo requires an agent session on a task branch, and the session cannot be read: {unread}'
    if not judged:
        return None
    work = [ref for ref in pushed if not ref.deleted and not _claims_only(root, ref)]
    if pushed and not work:
        return None
    heads = [_head(ref) for ref in work]
    if work and all(taskledger.slug_on(head) for head in heads):
        return next((said for head in heads if (said := _off_task(root, head))), None)
    return _off_task(root, taskledger.branch_of(root))


def _git_out(root: Path, *args: str) -> str:
    done = _door.run(
        [shutil.which('git') or 'git', '-C', str(root), *args],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=30,
    )  # fmt: skip
    return done.stdout.strip() if done.returncode == 0 else ''


def _claims_only(root: Path, ref: PushedRef) -> bool:
    """Whether *ref* creates a branch at one commit changing no file -- its tree is its one parent's: a claim."""
    if (
        not ref.created
        or len(_git_out(root, 'rev-list', '--parents', '-n', '1', ref.local_sha).split()) != _ITSELF_AND_ONE_PARENT
    ):
        return False
    tree = _git_out(root, 'rev-parse', f'{ref.local_sha}^{{tree}}')
    return bool(tree) and tree == _git_out(root, 'rev-parse', f'{ref.local_sha}^1^{{tree}}')


def _task_slug(root: Path) -> str | None:
    task = taskledger.task_of(root)
    return None if task is None else slug_of(task)


def record(root: Path, kind: str, url: str) -> str | None:
    """Append ``<kind> opened: <url>`` to the journal of *root*'s task through the task door; the line, or ``None``."""
    from dev_lab.dev import task as door  # noqa: PLC0415 -- the door's imports only when a PR or issue opened

    try:
        if not required(root) or (slug := _task_slug(root)) is None:
            return None
        return door.append(slug, 'log', f'{kind} opened: {url}')
    except (ValueError, LookupError) as unread:
        return f'{RULE}: not recorded in the task journal: {unread}'


def task_prs(task: str) -> tuple[int, ...]:
    """The PR numbers *task*'s journal records as opened (:func:`record`), in order, each once.

    Raises:
        TaskUnreadable: the task has no journal in the ledger.

    """
    try:
        shown = (taskledger.ledger() / task / 'JOURNAL.md').read_text(encoding='utf-8')
    except (OSError, LookupError) as unread:
        msg = f'task {task} has no journal in the ledger ({unread}).\nDoor: python -m dev_lab.dev.task list'
        raise TaskUnreadable(msg) from None
    numbers: list[int] = []
    for url in _OPENED.findall(shown):
        if (pull := _PULL.search(url)) is not None and int(pull.group(1)) not in numbers:
            numbers.append(int(pull.group(1)))
    return tuple(numbers)


class _Pr(Protocol):
    @property
    def head_sha(self) -> str: ...


class _PrHeads(Protocol):
    def pr_view(self, number: int) -> _Pr: ...


def watch_argv(words: Sequence[str], client: Callable[[], _PrHeads]) -> list[str]:
    """``forge watch`` argv with ``--task <slug>`` replaced by the head shas of every PR the task records.

    Raises:
        TaskUnreadable: no slug, an unreadable journal, or no PR head recorded.

    """
    at = list(words).index('--task')
    if at + 1 >= len(words):
        msg = '--task needs a task slug'
        raise TaskUnreadable(msg)
    task = words[at + 1]
    prs = task_prs(task)
    forge = client() if prs else None
    heads = [head for n in prs if forge is not None and (head := forge.pr_view(n).head_sha)]
    if not heads:
        msg = f'task {task} records no open PR head'
        raise TaskUnreadable(msg)
    return [*heads, *words[:at], *words[at + 2 :]]


def main(argv: Sequence[str] | None = None) -> int:
    """The ``task-bound`` hook row: exit 1 with :func:`refusal`'s line, else 0.

    At pre-push (no message-file argument) git's ref lines arrive on stdin; at commit-msg the message file is *argv*.
    """
    words = sys.argv[1:] if argv is None else argv
    lines = sys.stdin.read().splitlines() if not words and sys.stdin is not None and not sys.stdin.isatty() else []
    root = Path.cwd()
    if (refused := refusal(root, env=os.environ, pushed=pushed_refs(lines))) is not None:
        emit(refused, err=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

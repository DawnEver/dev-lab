"""The rename exit of ``PUBLISH-IS-THE-LOCAL-REF`` and ``ORIGIN-HOLDS-DECLARED-BRANCHES``: a door that opens.

A rename is a door only when its target differs from the branch's name and no other branch holds it (v1 #1646:
the remedy once renamed a branch to itself, and ``git branch -m`` fails on a held name). A held target is named
with its holder and two doors: free it (merge-or-delete through ``branchprune``, or remove the worktree that has it
checked out) or rename to the first free ``<target>-<n>``.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import lab_commons.launch as _launch

from dev_lab.dev.taskledger import DOOR, head_for

_GIT = shutil.which('git') or 'git'
_HEADS = 'refs/heads/'
_PRUNE = 'python -m dev_lab.dev.branchprune delete'


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _launch.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=False, timeout=60
    )


def _exists(root: Path, ref: str) -> bool:
    return _git(root, 'rev-parse', '-q', '--verify', f'{ref}^{{commit}}').returncode == 0


def holder(root: Path, branch: str) -> Path | None:
    """The worktree of *root*'s repository that has *branch* checked out, or ``None``."""
    tree: Path | None = None
    for line in _git(root, 'worktree', 'list', '--porcelain').stdout.splitlines():
        if line.startswith('worktree '):
            tree = Path(line.removeprefix('worktree '))
        elif line == f'branch {_HEADS}{branch}':
            return tree
    return None


def _held(root: Path, name: str, *, remote: bool) -> str | None:
    """What holds *name* here: the local branch, or (*remote*) origin's branch as last fetched; else ``None``."""
    if _exists(root, f'{_HEADS}{name}'):
        return f'the local branch {name}'
    if remote and _exists(root, f'refs/remotes/origin/{name}'):
        return f'origin/{name}'
    return None


def _free(root: Path, target: str) -> str:
    """The first ``<target>-<n>`` (n >= 2) neither a local branch nor origin holds."""
    n = 2
    while _held(root, f'{target}-{n}', remote=True):
        n += 1
    return f'{target}-{n}'


def _command(branch: str, target: str) -> str:
    return f'`git branch -m {branch} {target}` then `push -u origin {target}`'


def rename_to(root: Path, branch: str, target: str, *, remote: bool = False) -> str:
    """The exit for *branch* to be published as *target*: rename it, or name what holds *target* and the doors.

    *remote* counts origin's branch as a holder too -- for a NEW name; a push onto *target* means to update it.
    """
    if target == branch:
        feature = branch.rsplit('/', 1)[-1]
        return (
            f'{branch} already has that name, so no rename helps: {DOOR}; then push it as {head_for("<task>", feature)}'
        )
    tree = holder(root, target)
    if tree is not None and tree.resolve() != root.resolve():
        return (
            f'{target} is checked out in the worktree {tree}, so the rename cannot run: free the name with '
            f'`python -m dev_lab.dev.worktrees --remove {tree.name}` (refused while it holds unlanded work: land or '
            f'salvage that first), then rename it and push: {_command(branch, target)}'
        )
    if tree is None and (held := _held(root, target, remote=remote)):
        free = _free(root, target)
        return (
            f'{held} already holds that name, so `git branch -m {branch} {target}` cannot run: free it by '
            f'merge-or-delete (`{_PRUNE} {target}`, refused while unmerged, naming its merge door), or rename to the '
            f'free name: {_command(branch, free)}'
        )
    return f'rename it and push: {_command(branch, target)}'


def rename_remedy(root: Path, branch: str, task: str | None = None) -> str:
    """The ONE exit for a feature on a local branch origin does not hold: rename it to its ``pr/`` name, push that.

    ``fix/x`` becomes ``pr/x`` (the namespace dropped, the feature kept), so P6 and P2 name the same command
    and the first remedy never walks into the second refusal (2026-11-02, dev-lab #68). A checkout working on task
    *task* (a slug, :func:`dev_lab.dev.taskledger.task_of`) gets its task's head ``pr/<task>/x`` instead.
    """
    target = f'pr/{branch.split("/", 1)[-1]}' if task is None else head_for(task, branch.rsplit('/', 1)[-1])
    return rename_to(root, branch, target, remote=True)

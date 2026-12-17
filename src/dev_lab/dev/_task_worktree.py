"""EXECUTION of ``task start`` (:mod:`dev_lab.dev.taskclaim`): a task branch's worktree, its place and its hooks.

A claimed integration branch and a local lane are worked in ``<worktree home>/<slug>-<feature>``
(:func:`dev_lab.dev.worktreeplace.home`); the worktree is made with the native opt-out a source-only start asks for,
and its Git hooks are wired before anything is said done.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev import _git_config, nativelane
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.forge import _GIT
from dev_lab.dev.hook_install import HookInstallError, declared_stages, install
from dev_lab.dev.worktreeplace import home

__all__ = ['add_worktree', 'git', 'leaf', 'must', 'place_for', 'wire_claim', 'worktree_of']

_GIT_TIMEOUT_S: Final = 120


def git(root: Path, *args: str) -> tuple[int, str]:
    """``git -C <root> <args>``: its exit code and its stdout (else its stderr), stripped."""
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=_GIT_TIMEOUT_S,
    )  # fmt: skip
    return done.returncode, (done.stdout.strip() or done.stderr.strip())


def must(root: Path, *args: str) -> str:
    """:func:`git`'s output, or :class:`TaskRefused` naming the command, the checkout and git's words."""
    code, out = git(root, *args)
    if code != 0:
        msg = f'git {" ".join(args)} failed in {root.as_posix()}: {out}'
        raise TaskRefused(msg)
    return out


def leaf(branch: str) -> str:
    """The worktree leaf of task branch *branch* (``pr/`` or ``lane/`` ``<slug>/<feature>``): ``<slug>-<feature>``."""
    return branch.partition('/')[2].replace('/', '-')


def place_for(root: Path, branch: str) -> Path:
    """Where *branch*'s worktree is made: ``<worktree home>/<slug>-<feature>``."""
    return home(Path(must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')).parent) / leaf(branch)


def worktree_of(root: Path, branch: str) -> Path | None:
    """The worktree on THIS machine that has *branch* checked out, or ``None``."""
    path = None
    for line in must(root, 'worktree', 'list', '--porcelain').splitlines():
        if line.startswith('worktree '):
            path = Path(line.removeprefix('worktree '))
        elif line == f'branch refs/heads/{branch}' and path is not None:
            return path
    return None


def add_worktree(root: Path, where: Path, *args: str, source_only: bool) -> None:
    """``git worktree add <args>``, giving post-checkout the native opt-out before it can start the bootstrap."""
    config = ('-c', f'{nativelane.KEY}=false') if source_only else ()
    must(root, *config, 'worktree', 'add', '-q', *args)
    # A clone without post-checkout still needs the same durable, worktree-local declaration.
    if source_only and (why := nativelane.set_source_only(where, enabled=True)):
        msg = f'{why}\nDoor: repair this worktree config, then resume the claim.'
        raise TaskRefused(msg)


def wire_claim(where: Path, branch: str, then: str) -> None:
    """Leave the worktree *where* of *branch* protected without bootstrapping it; *then* is the door's next step."""
    try:
        if declared_stages(where):
            install(where)
    except (HookInstallError, _git_config.ConfigWriteError, OSError, ValueError, subprocess.SubprocessError) as failed:
        msg = (
            f'{branch} is started and its worktree is {where.as_posix()}, but Git hooks are not wired: {failed}.\n'
            f'Door: `python -m dev_lab.dev.hook_install --repo "{where.as_posix()}" --install`, then {then}'
        )
        raise TaskRefused(msg) from failed

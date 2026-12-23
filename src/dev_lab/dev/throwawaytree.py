"""A THROWAWAY CHECKOUT AT A COMMIT: :func:`detached_worktree`, for work that needs every file of a sha and no lane.

The relock, a landing's checks, the head gate and the merged-result compile each write one, use it and remove it. It is
removed when its creation fails too: a git cut off mid-checkout leaves the tree registered and locked. Moved out of
:mod:`dev_lab.dev.relock`, which was only its first user, on 2026-12-23.
"""

from __future__ import annotations

import contextlib
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.labsession import machine_env
from dev_lab.dev.lockcheck import mount_submodules
from dev_lab.dev.nativelane import SCRATCH_KEY

__all__ = ['TREE_WALL_S', 'CheckoutFailed', 'detached_worktree']

#: A whole checkout's bound, seconds: writing or deleting every file of the largest consumer on a busy box. The
#: forge's own bound cut a 52 s checkout off mid-write (2026-12-23), and every landing that needed one was refused.
TREE_WALL_S: Final = 1800
#: How much of the sha names the tree.
_SHORT: Final = 12


class CheckoutFailed(OSError):
    """git could not write the tree, with what it said."""


def _git(root: Path, *argv: str, wall_s: float = _GIT_TIMEOUT_S) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *argv], capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,
        timeout=wall_s, env=machine_env(root),  # the forge's, no session's
    )  # fmt: skip
    return done.returncode, (done.stdout + done.stderr).strip()


def _must(root: Path, *argv: str, wall_s: float = _GIT_TIMEOUT_S) -> str:
    code, out = _git(root, *argv, wall_s=wall_s)
    if code != 0:
        msg = f'git {" ".join(argv)} failed in {root}: {out}'
        raise CheckoutFailed(msg)
    return out


def _drop(root: Path, tree: Path) -> None:
    """Remove worktree *tree*, its registration and whatever files outlived it."""
    _git(root, 'worktree', 'remove', '--force', '--force', str(tree), wall_s=TREE_WALL_S)  # twice: a killed run's lock
    shutil.rmtree(tree, ignore_errors=True)  # files a pruned registration left behind
    _git(root, 'worktree', 'prune')


@contextlib.contextmanager
def detached_worktree(root: Path, sha: str) -> Iterator[Path]:
    """A detached worktree of *root* at *sha* under its git directory, with its submodules; removed after."""
    common = Path(_must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    tree = common / 'relock' / sha[:_SHORT]
    _drop(root, tree)
    # Its caller bootstraps it: no post-checkout follow may race that bootstrap for the build lock (2026-12-09).
    add = ('-c', f'{SCRATCH_KEY}=false', 'worktree', 'add', '--quiet', '--detach', str(tree), sha)
    try:
        _must(root, *add, wall_s=TREE_WALL_S)
        mount_submodules(root, tree)
        yield tree
    finally:
        _drop(root, tree)


# ORIGINAL: 2026-12-23, split from relock: four doors write a throwaway checkout
__provenance__ = ('original',)

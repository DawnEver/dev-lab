"""THE MERGE TRAIN'S CANDIDATE, from git objects alone: each rider merged in order onto the integration tip.

No checkout and no index are touched: each step is git's three-way merge (:func:`dev_lab.dev.prcatchup.merged_tree`)
committed with ``commit-tree`` (parents: the chain so far, the rider's head). A conflicted ONE-SOURCE file
(``*.lock``) takes the chain's side whole, as the catch-up does (:mod:`dev_lab.dev.prcatchup`); a real conflict keeps
the rider out of this train, said with its paths. A rider whose head the chain already holds adds no commit.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev._mergetrain_core import Candidate, Rider
from dev_lab.dev.labsession import trailers
from dev_lab.dev.prcatchup import ONE_SOURCE, CatchUpError, merged_tree

__all__ = ['build_candidate', 'touched_crates']

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120


def _git(root: Path, *args: str, stdin: str | None = None) -> str:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='surrogateescape',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode:
        msg = f'git {args[0]} failed: {done.stderr.strip()}'
        raise CatchUpError(msg)
    return done.stdout


def _holds(root: Path, tip: str, head: str) -> bool:
    argv = [_GIT, '-C', str(root), 'merge-base', '--is-ancestor', head, tip]
    return not _door.run(argv, check=False, timeout=_GIT_TIMEOUT_S).returncode


def build_candidate(
    root: Path, base: str, riders: Sequence[Rider], *, integration: str, one_source: Sequence[str] = ONE_SOURCE
) -> Candidate:
    """Merge *riders* in order onto commit *base* in *root*'s object store: the :class:`Candidate` chain."""
    tip, merged, chain, conflicted = base, list[Rider](), list[str](), list[tuple[Rider, tuple[str, ...]]]()
    for rider in riders:
        if _holds(root, tip, rider.head):
            continue
        tree, real, taken = merged_tree(root, tip, rider.head, side=tip, one_source=one_source)
        if real:
            conflicted.append((rider, real))
            continue
        declared = [f"{path}: one-source -- regenerated from one source, the train's side whole" for path in taken]
        subject = f'chore(merge): train #{rider.number} {rider.branch} into {integration}'
        message = '\n\n'.join(part for part in (subject, '\n'.join(declared), '\n'.join(trailers())) if part) + '\n'
        tip = _git(root, 'commit-tree', tree, '-p', tip, '-p', rider.head, '-F', '-', stdin=message).strip()
        merged.append(rider)
        chain.append(tip)
    return Candidate(base, tuple(merged), tuple(chain), tuple(conflicted))


def touched_crates(root: Path, base: str, sha: str) -> tuple[str, ...]:
    """The ``Cargo.toml`` manifests owning a path *sha* changes from *base*: the nearest one above it."""
    manifests = {
        str(PurePosixPath(path).parent)
        for path in _git(root, 'ls-tree', '-r', '--name-only', sha).splitlines()
        if PurePosixPath(path).name == 'Cargo.toml'
    }
    owners: set[str] = set()
    for path in _git(root, 'diff', '--name-only', base, sha).splitlines():
        for folder in PurePosixPath(path).parents:
            if str(folder) in manifests:
                owners.add((folder / 'Cargo.toml').as_posix())
                break
    return tuple(sorted(owners))

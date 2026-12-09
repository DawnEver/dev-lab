"""A NATIVE BUILD USES ITS LOCK: crates resolve from the committed ``Cargo.lock``, never fresh.

A build that resolves fresh takes whatever a registry holds that day (2026-12-02, an HPC prep: ndarray 0.17
resolved where the author's lock pins 0.16, and the build broke). Two halves:

* :data:`LOCKED_ENV` -- the environment every native build runs under: maturin's PEP 517 backend splits
  ``MATURIN_PEP517_ARGS`` into its ``maturin build`` argv (maturin ``__init__.get_maturin_pep517_args``), so a
  ``uv sync`` that builds a path dependency runs cargo ``--locked``.
* :func:`refusal` / :func:`refuse` -- a checkout whose commit tracks a cargo workspace but not that workspace's
  ``Cargo.lock`` is refused BEFORE any build is asked (an HPC prep job, a local dependency sync), naming whether
  the lock is untracked or gitignored and the door: commit it.

Details: docs-src/dev/refusals.md#native-build-uses-its-lock.
"""

from __future__ import annotations

import shutil
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev import cargostep

__all__ = ['LOCKED_ENV', 'RULE', 'UnlockedNative', 'refusal', 'refuse']

RULE: Final = 'NATIVE-BUILD-USES-ITS-LOCK'
#: What makes a maturin build through ``uv sync`` run cargo ``--locked``.
LOCKED_ENV: Final[dict[str, str]] = {'MATURIN_PEP517_ARGS': '--locked'}


class UnlockedNative(ValueError):
    """A checkout declaring a native extension whose commit tracks no ``Cargo.lock`` for it."""


def _git(root: Path, *args: str) -> int:
    git = shutil.which('git') or 'git'
    return _door.run([git, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8').returncode


def refusal(root: Path, sha: str = 'HEAD') -> str | None:
    """Why *root* at *sha* may not build natively (a workspace without its tracked lock); ``None`` when it may."""
    for manifest in cargostep.workspaces_at(root, sha):
        lock = (PurePosixPath(manifest).parent / 'Cargo.lock').as_posix()
        if _git(root, 'cat-file', '-e', f'{sha}:{lock}') == 0:
            continue
        cause = 'gitignored' if _git(root, 'check-ignore', '-q', '--no-index', lock) == 0 else 'untracked'
        return (
            f'{RULE}: {root.name} declares a native extension ({manifest}) but {sha} tracks no {lock} ({cause}), '
            f'so cargo would resolve crates fresh instead of as pinned -- commit the lock: '
            f'{"un-ignore it, then " if cause == "gitignored" else ""}git add {lock} (cargo generate-lockfile '
            f'writes one), commit and push; the build then runs --locked'
        )
    return None


def refuse(root: Path, sha: str = 'HEAD') -> None:
    """Raise :class:`UnlockedNative` with :func:`refusal`'s reason when *root* at *sha* may not build natively."""
    if why := refusal(root, sha):
        raise UnlockedNative(why)

"""``forge land``'s CHECKS of one tree: the family's static judges, run in a detached worktree, each bounded.

ONE check set for both moments of a landing (:mod:`dev_lab.dev.forgeland`): BEFORE the merge, on the tree the merge
would make, so a red PR is skipped instead of landing red; and AFTER it, on integration's new tip, so an untested
landing never leaves integration refusing every verify (consumer #2102, #2138). The set is what ``verify`` runs beside
pytest -- OWNER-DAG (:mod:`dev_lab.dev.ownerdag`) and each :data:`~dev_lab.dev.verifysteps.LINT_STEPS` step -- plus
``cargo check`` of every workspace (:func:`dev_lab.dev.cargostep.argv`) when the change touches Rust (consumer #2227:
a removed fn still called). The tests stay the forge's (VERDICTS-FROM-THE-FORGE). Nothing runs in the caller's
checkout: the tree is :func:`dev_lab.dev.relock.detached_worktree`'s, removed after. Every check is bounded by what
is left of the PR's deadline; past it :class:`DeadlineSpent` names the check.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev import cargostep
from dev_lab.dev.harness import child_env
from dev_lab.dev.relock import detached_worktree
from dev_lab.dev.verifysteps import LINT_STEPS, lint_arguments

__all__ = ['OWNER_DAG', 'Checked', 'DeadlineSpent', 'commands', 'run_checks', 'rust_touched']

#: The OWNER-DAG check's name, as an outcome names it.
OWNER_DAG: Final = 'ownerdag'
_TAIL: Final = 160


class DeadlineSpent(Exception):
    """The PR's deadline ran out; the message names the phase it ran out in."""


@dataclass(frozen=True)
class Checked:
    """The checks of one tree: each failed one as ``name (its last output line)``; green when none failed."""

    failed: tuple[str, ...] = ()

    @property
    def green(self) -> bool:
        """Whether every check passed."""
        return not self.failed


def rust_touched(paths: Iterable[str]) -> bool:
    """Whether *paths* change Rust: a ``.rs`` file or a ``Cargo.toml``."""
    return any(path.endswith('.rs') or PurePosixPath(path).name == 'Cargo.toml' for path in paths)


def commands(tree: Path, *, rust: bool) -> list[tuple[str, list[str]]]:
    """``(name, argv)`` of every check of *tree*, in order; ``cargo check`` per workspace only when *rust*."""
    found = [(OWNER_DAG, [sys.executable, '-m', 'dev_lab.dev.ownerdag'])]
    found += [(name, [sys.executable, '-m', *lint_arguments(tree, arguments)]) for name, arguments in LINT_STEPS]
    if rust:
        cargo = shutil.which('cargo') or 'cargo'
        found += [
            (f'cargo check {one}', cargostep.argv(cargo, one, 'check')) for one in cargostep.tracked_workspaces(tree)
        ]
    return found


def _last_line(done: subprocess.CompletedProcess[str]) -> str:
    lines = [line.strip() for line in f'{done.stdout}\n{done.stderr}'.splitlines() if line.strip()]
    return lines[-1][:_TAIL] if lines else f'exit {done.returncode}'


def run_checks(root: Path, sha: str, *, rust: bool, until: float, now: Callable[[], float]) -> Checked:
    """Every :func:`commands` check of commit *sha* of *root*, each within what is left before *until* (on *now*).

    RAISES :class:`DeadlineSpent` naming the check the deadline ran out in.
    """
    failed: list[str] = []
    with detached_worktree(root, sha) as tree:
        for name, argv in commands(tree, rust=rust):
            if (left := until - now()) <= 0:
                msg = f'before the check `{name}` of {sha[:12]}'
                raise DeadlineSpent(msg)
            try:
                done = _door.run(argv, cwd=tree, input='', capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=left, check=False,
                                 env=child_env({'PYO3_PYTHON': sys.executable}))  # fmt: skip
            except subprocess.TimeoutExpired:
                msg = f'in the check `{name}` of {sha[:12]} (cut after {left:.0f} s)'
                raise DeadlineSpent(msg) from None
            if done.returncode:
                failed.append(f'{name} ({_last_line(done)})')
    return Checked(tuple(failed))


# ORIGINAL: 2026-12-04, the integrator's landing script's pre- and post-merge checks as one bounded set
__provenance__ = ('original',)

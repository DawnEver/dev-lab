"""WHICH TESTS A CHANGE REACHES -- ``verify --changed [RANGE]`` runs exactly those.

ONE REACH, NOT TWO. Whether a change can alter a test's outcome is already answered by
:mod:`dev_lab.dev.footprint` -- the static footprint the forge carries an outcome across commits by: the test
file, its ``conftest.py``/``__init__.py`` chain, the transitive closure of its in-repo imports, pytest's own
configuration, and EVERYTHING for a module that reads the repo by path unless ``[tool.dev_lab.carry]`` declares
what it reads. Selection is that same relation read the other way, so a repo declares its remainder once
(``[tool.dev_lab.carry] everywhere`` / ``reads``), never a second table for selection.

The footprints are read off the WORKING TREE (:meth:`~dev_lab.dev.footprint.Footprints.working`), so an
uncommitted edit and a new test file are selected; the changed paths come from ``git diff --name-only`` against
*RANGE* (default ``HEAD``) plus untracked files.
"""

from __future__ import annotations

import shutil
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.codeplace import scratch_placement
from dev_lab.dev.footprint import Footprints
from dev_lab.dev.irschema import changed_reach
from dev_lab.dev.producer import ProducerExit

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['changed_paths', 'changed_selection', 'select', 'work_since']

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120


def select(footprints: Footprints, changed: list[str]) -> tuple[str, ...]:
    """The test files whose footprint *changed* (repo-relative POSIX paths) reaches, sorted."""
    return tuple(sorted(test for test in footprints.tests() if footprints.reaches(test, changed)))


def changed_paths(root: Path, range_spec: str) -> list[str]:
    """The repo-relative POSIX paths *range_spec* changed (``git diff --name-only``), plus untracked files.

    An empty *range_spec* means the working tree against ``HEAD``.

    Raises:
        ValueError: git refuses the range; the message names it and git's answer.

    """
    done = _door.run(
        [_GIT, '-C', str(root), 'diff', '--name-only', '-z', range_spec or 'HEAD', '--'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode != 0:
        why = f'git diff {range_spec or "HEAD"} failed: {done.stderr.strip()}'
        raise ValueError(why)
    names = set(filter(None, done.stdout.split('\0')))
    if not range_spec:
        extra = _door.run(
            [_GIT, '-C', str(root), 'ls-files', '--others', '--exclude-standard', '-z'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=_GIT_TIMEOUT_S,
        )
        names.update(filter(None, extra.stdout.split('\0')))
    return sorted(names)


def work_since(root: Path, base: str) -> list[str]:
    """What the branch's work changed since *base*, uncommitted and untracked files included, the scratch sink left out.

    Raises:
        ValueError: git refuses *base*.

    """
    sink = PurePosixPath(scratch_placement(root).scratch)
    changed = {*changed_paths(root, ''), *changed_paths(root, base)}
    return sorted(path for path in changed if not PurePosixPath(path).is_relative_to(sink))


def changed_selection(root: Path, range_spec: str) -> tuple[str, ...] | int:
    """The paths ``--changed`` selects, or the exit code when it selects nothing to run."""
    try:
        changed = changed_paths(root, range_spec)
        changed = changed_reach(root, changed, range_spec)  # an IR change reaches by its class (dev.irschema)
    except ValueError as why:
        emit(f'verify: refused -- --changed: {why}', err=True)
        return ProducerExit.USAGE
    try:
        footprints = Footprints.working(root)
        picked = select(footprints, changed)
    except ValueError as why:
        emit(f'verify: refused -- --changed: {why}', err=True)
        return ProducerExit.USAGE
    if not picked:
        emit(f'verify: --changed selects no test -- {len(changed)} changed path(s) reach none; nothing ran.')
        return ProducerExit.PASS
    if len(picked) == len(footprints.tests()):
        emit('verify: --changed reaches every test file: this is the whole suite, not a selection', err=True)
        return ()
    emit(f'verify: --changed selects {len(picked)} test file(s) from {len(changed)} change(s)')
    return picked

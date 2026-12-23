"""THE OS TIERS OF A RUN (D178, D179): which OSes a pull request runs, and into how many shards each OS's legs split.

D178 (user ruling 2026-12-10): every pull request runs and must pass Linux ``tests/base``; the Windows and macOS legs
run on a pull request ONLY when it touches a platform-sensitive path (:func:`touches_platform`), and otherwise run on
the nightly schedule and the promotion dispatch, where a red one is raised loudly (:mod:`dev_lab.dev.nightlyred`).
The paths are DATA -- :data:`FAMILY_PLATFORM_PATHS`, ``fnmatch`` globs over repo-relative posix paths -- and a repo
replaces them in its pyproject::

    [tool.dev_lab.parts]
    platform_paths = ["native/*", ".github/*"]   # replaces the family list
    shards = { windows = 2 }                       # D179: overrides one OS's count; the others keep the family's

A change nobody can name (no base, an unresolvable one) is platform-sensitive: a wider run, never a silent narrow one.

D179: a slow OS's legs split across :func:`shard_counts` parallel jobs (:mod:`dev_lab.dev.partshards`). PURE but for
:func:`changed_paths`, which asks git.
"""

from __future__ import annotations

import fnmatch
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.compute.probe import OS_NAMES

from dev_lab.dev.family import declared_in
from dev_lab.dev.harness import SHARD_ENV

__all__ = [
    'FAMILY_PLATFORM_PATHS',
    'FAMILY_SHARDS',
    'RECORDS_VAR',
    'SHARD_ARGS',
    'SHARD_JOB',
    'SHARD_NAME',
    'SHARD_VAR',
    'changed_paths',
    'platform_paths',
    'pull_request_systems',
    'shard_counts',
    'sharded',
    'touches_platform',
]

#: The paths whose change can break one OS and not another (D178): hooks and agent settings, the box and the
#: launch door, process/signal/stop handling, shell-line modules (the HPC account's login lines), the CI
#: workflows and their base, and path/encoding helpers.
FAMILY_PLATFORM_PATHS: Final[tuple[str, ...]] = (
    '.claude/*',
    '*hooks/*',
    '*hook_install*',
    '*/box/*',
    '*box.py',
    '*launch*',
    '*heavybox*',
    '*nativelane*',
    '*process*',
    '*signal*',
    '*stop*',
    '*reap*',
    '*/hpcaccount/*',
    '*shell*',
    '.github/*',
    '*ci_base.toml',
    '*ciworkflow*',
    '*jobparts*',
    '*ostiers*',
    '*partshards*',
    '*path*.py',
    '*encoding*',
    '*/temp.py',
)

#: The parallel shards each OS's part legs split into (D179); a repo overrides one OS by ``shards``.
FAMILY_SHARDS: Final[Mapping[str, int]] = {'linux': 1, 'macos': 4, 'windows': 4}

#: The producer's environment naming its shard (``<i>/<N>``) and where its record goes (:mod:`dev_lab.dev.partshards`).
SHARD_VAR: Final = SHARD_ENV
RECORDS_VAR: Final = 'DEV_LAB_SHARD_RECORDS'
#: What a shard's job name adds to its row's context (``ci_base.toml`` ``jobs.part.name``), and the template
#: spelling of that suffix and of the produce step's shard arguments, which a hosted part's own job drops.
SHARD_JOB: Final = ' shard '
SHARD_NAME: Final = "${{ matrix.shard && format(' shard {0}', matrix.shard) || '' }}"
SHARD_ARGS: Final = ' --shard "${{ matrix.shard }}" --records "${{ runner.temp }}/shard-records"'

#: The OS a pull request always runs (D178): the gate every PR must pass.
_GATE_SYSTEM: Final = 'linux'


def _parts(text: str) -> Mapping[str, Any]:
    return declared_in(text, 'parts')


def platform_paths(text: str) -> tuple[str, ...]:
    """The platform-sensitive globs pyproject *text* declares (``platform_paths``), else :data:`FAMILY_PLATFORM_PATHS`.

    Raises:
        ValueError: the value is not an array of non-empty strings; the message names the key.

    """
    value = _parts(text).get('platform_paths', FAMILY_PLATFORM_PATHS)
    if isinstance(value, str) or not all(isinstance(one, str) and one for one in value):
        msg = f'[tool.dev_lab.parts] platform_paths = {value!r}: an array of fnmatch globs, e.g. [".github/*"]'
        raise ValueError(msg)
    return tuple(value)


def shard_counts(text: str) -> dict[str, int]:
    """Each OS's shard count: :data:`FAMILY_SHARDS` under pyproject *text*'s ``shards`` table.

    Raises:
        ValueError: a key is no OS, or a count is not a positive integer; the message names the key.

    """
    value = _parts(text).get('shards', {})
    systems = set(OS_NAMES.values())
    if not isinstance(value, Mapping) or not all(
        key in systems and isinstance(count, int) and not isinstance(count, bool) and count > 0
        for key, count in value.items()
    ):
        msg = f'[tool.dev_lab.parts] shards = {value!r}: a table of {sorted(systems)} to a positive count'
        raise ValueError(msg)
    return {**FAMILY_SHARDS, **value}


def sharded(
    found: Iterable[dict[str, Any]], counts: Mapping[str, int], system_of: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Each row of *found* as its runner's OS's *counts* shards (``shard = "<i>/<N>"``); a count of 1 keeps it whole.

    *system_of* names each row's ``runs-on`` OS (:data:`dev_lab.dev.jobparts.HOSTED_RUNNERS`, inverted).
    """
    out: list[dict[str, Any]] = []
    for row in found:
        count = counts.get(system_of.get(row['runs-on'], ''), 1)
        out += [row] if count == 1 else [{**row, 'shard': f'{i}/{count}'} for i in range(1, count + 1)]
    return out


def touches_platform(paths: Iterable[str] | None, globs: Iterable[str]) -> bool:
    """Whether any of *paths* matches a glob of *globs*; ``None`` (the change is unknown) counts as touching."""
    if paths is None:
        return True
    patterns = tuple(globs)
    return any(fnmatch.fnmatchcase(path, glob) for path in paths for glob in patterns)


def pull_request_systems(*, platform: bool) -> tuple[str, ...]:
    """The OSes a pull request's OS-free parts run on: Linux, and every OS when it touches a *platform* path."""
    return tuple(sorted(OS_NAMES.values())) if platform else (_GATE_SYSTEM,)


def changed_paths(root: Path, base: str) -> tuple[str, ...] | None:
    """The paths HEAD changed since its merge base with *base* in *root*'s checkout; ``None`` when that is unknown."""
    git = shutil.which('git') or 'git'
    if not base:
        return None
    fork = _door.run(
        [git, '-C', str(root), 'merge-base', base, 'HEAD'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    if fork.returncode != 0:
        return None
    diff = _door.run(
        [git, '-C', str(root), 'diff', '--name-only', fork.stdout.strip(), 'HEAD'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    return tuple(line for line in diff.stdout.splitlines() if line) if diff.returncode == 0 else None


__provenance__ = ('original',)

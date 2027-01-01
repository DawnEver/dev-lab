"""US-SPELLING-IS-CHECKED: typos, in locale en-us, over the identifiers, file names, docs and memory of a tree.

User ruling 2026-11-24 (v1-migration D35): the family spells US English. ``verify`` runs this module as a lint
step (:data:`dev_lab.dev.verifysteps.LINT_STEPS`), so every verify in every family repo checks it.

ONE CONFIG, DEV-LAB'S: :data:`CONFIG` ships in this package and every repo's run passes it to typos; no repo
carries a copy, so the vocabulary moves for the whole family at one relock.

WHAT IS CHECKED: every TRACKED file (issue #995: an untracked build artifact is never scanned) except dated memory
that is already history. A published memory entry is immutable (the memory rules refuse an edit), so it is checked
only while it is NEW: an entry dated before the ruling (:data:`dev_lab.dev.memoryentry.MEMORY_CUTOFF`) is never
checked, and one dated on or after it is skipped once it sits byte-identical at the repo's declared integration branch
(``[tool.dev_lab.integrator] integration``), read from ``origin/<integration>`` with no fetch (:func:`published`).
A new or locally changed entry is checked like any other file; a repo declaring no integration branch, or whose
ref is absent, falls back to the cutoff alone. A BINARY file
(a NUL in its head: an ``.npz`` golden) is never handed to typos, so ``--write`` cannot rewrite one; the
config's ``[files]`` excludes hold for the explicit file list too (``--force-exclude``), so declared data and
rendered machine data are never checked nor written.

Exit codes follow :func:`dev_lab.dev.reports.read_lint`: ``0`` clean, ``1`` findings (printed), ``2`` the
checker did not run. ``--write`` lets typos fix every unambiguous finding in place, except in CODE
(:data:`CODE_SUFFIXES`): a finding there is reported and refused with the door ``spelling-ignore``
(:data:`CODE_REFUSAL`), since a name in code may be a third-party API's.
"""

from __future__ import annotations

import argparse
import io
import shutil
import sys
import sysconfig
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import IO, Final

import lab_commons.launch as _door

from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.memoryentry import DATED_MEMORY, memory_history

__all__ = [
    'CLEAN',
    'CODE_REFUSAL',
    'CODE_SUFFIXES',
    'CONFIG',
    'ERRORED',
    'FOUND',
    'INSTALL_DOOR',
    'binary',
    'check',
    'check_files',
    'checked',
    'is_binary',
    'main',
    'published',
]

#: The family's one typos config.
CONFIG: Final = Path(__file__).with_name('typos.toml')

CLEAN: Final = 0
FOUND: Final = 1
ERRORED: Final = 2

#: What a missing checker is fixed by: typos ships in the ``dev-lab[test]`` kit.
INSTALL_DOOR: Final = 'python -m dev_lab.dev.dep --sync (typos ships in the dev-lab[test] extra)'

_GIT: Final = shutil.which('git') or 'git'
_TYPOS_FOUND: Final = 2
#: How much of a file's head is read to call it binary: git's own heuristic, a NUL in the first 8000 bytes.
_BINARY_HEAD: Final = 8000
# spelling-off (the measured third-party name)
#: Source files ``--write`` checks but never rewrites: a name in code may be a third-party API's (num-rational's
#: ``numer``), which only its owner can rename, and a rewrite breaks the build.
CODE_SUFFIXES: Final = frozenset({'.py', '.pyi', '.rs', '.js', '.mjs', '.ts', '.c', '.h', '.cpp', '.hpp', '.go'})
#: What a finding in code under ``--write`` is refused with: its cause and its door.
CODE_REFUSAL: Final = (
    'spelling --write: the findings above are in code and were NOT rewritten (a third-party API name such as '
    "num-rational's `numer` must keep its owner's spelling). Door: mark the line `spelling-ignore-line` (a block: "
    '`spelling-off` ... `spelling-on`), or a family-wide name in typos.toml [default.extend-identifiers]; rename '
    'your own name by hand.'
)
# spelling-on


def checked(
    paths: Iterable[str], *, upstream: Mapping[str, str] | None = None, local: Mapping[str, str] | None = None
) -> tuple[str, ...]:
    """*paths* (repo-relative, ``/``-separated) without the dated memory that is history.

    History is :func:`~dev_lab.dev.memoryentry.memory_history` (dated before the cutoff), or one whose *local* blob
    id equals its *upstream* one (the blob at ``origin/<integration>``): published and unchanged, so immutable.
    """
    upstream = upstream or {}
    local = local or {}

    def kept(path: str) -> bool:
        if DATED_MEMORY.match(path) is None:
            return True
        if memory_history(path):
            return False
        blob = upstream.get(path)
        return blob is None or local.get(path) != blob

    return tuple(path for path in paths if kept(path))


def published(root: Path) -> dict[str, str]:
    """``{path: blob}`` of the dated memory at ``origin/<integration>``; empty when none is declared or present."""
    try:
        integration = load_policy(root).integration
    except OSError, ValueError, RuntimeError:
        return {}
    done = _door.run(
        [_GIT, '-C', str(root), 'ls-tree', '-r', '-z', f'refs/remotes/origin/{integration}', '--', '.claude/memory'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=120,
    )
    if done.returncode != 0:
        return {}
    rows = (row.split('\t', 1) for row in done.stdout.split('\0') if row)
    return {path: meta.split()[2] for meta, path in rows if DATED_MEMORY.match(path)}


def _local_blobs(root: Path, paths: Iterable[str]) -> dict[str, str]:
    """The blob id git would store for each of *paths* as it sits in the working tree (filters applied)."""
    paths = list(paths)
    if not paths:
        return {}
    done = _door.run(
        [_GIT, '-C', str(root), 'hash-object', '--stdin-paths'],
        input='\n'.join(paths),
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
        timeout=120,
    )
    return dict(zip(paths, done.stdout.split(), strict=True))


def is_binary(path: Path) -> bool:
    """Whether *path* is binary by git's heuristic (a NUL in its head): never spelling-checked, never written."""
    with path.open('rb') as handle:
        return b'\0' in handle.read(_BINARY_HEAD)


def binary() -> Path | None:
    """The typos installed in THIS interpreter's environment, so the checker is the locked one."""
    name = 'typos.exe' if sys.platform == 'win32' else 'typos'
    path = Path(sysconfig.get_path('scripts')) / name
    return path if path.is_file() else None


def _files(root: Path) -> tuple[str, ...]:
    done = _door.run(
        [_GIT, '-C', str(root), 'ls-files', '-z', '--cached'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
        timeout=120,
    )
    return tuple(path for path in done.stdout.split('\0') if path and (root / path).is_file())


def check(root: Path, *, handle: IO[str], write: bool = False, paths: Sequence[str] = ()) -> int:
    """Run typos over *root*'s checked files (those of *paths*, when given); ``CLEAN``, ``FOUND`` or ``ERRORED``."""
    files = tuple(path for path in _files(root) if not paths or path in paths)
    upstream = published(root)
    local = _local_blobs(root, (path for path in files if path in upstream))
    return check_files(root, checked(files, upstream=upstream, local=local), handle=handle, write=write)


def check_files(root: Path, files: Iterable[str], *, handle: IO[str], write: bool = False) -> int:
    """Run typos over *files* (relative to *root*) under :data:`CONFIG`, its ``[files]`` excludes applied."""
    typos = binary()
    if typos is None:
        handle.write(f'typos is not installed in {sys.prefix}: {INSTALL_DOOR}\n')
        return ERRORED
    files = [path for path in files if not is_binary(root / path)]
    code = [path for path in files if Path(path).suffix in CODE_SUFFIXES] if write else []
    prose = [path for path in files if path not in code]
    codes = [_typos(typos, root, prose, handle=handle, write=write)]
    if code:
        said = io.StringIO()
        codes.append(_typos(typos, root, code, handle=said, write=False))
        if found := said.getvalue():
            handle.write(f'{found}{CODE_REFUSAL}\n')
    return max(codes)


def _typos(typos: Path, root: Path, files: list[str], *, handle: IO[str], write: bool) -> int:
    argv = [str(typos), '--config', str(CONFIG), '--force-exclude', '--format', 'brief', '--file-list', '-']
    done = _door.run(
        [*argv, *(('--write-changes',) * write)],
        cwd=root,
        input='\n'.join(files),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=600,
    )
    handle.write(done.stdout + done.stderr)
    if done.returncode == 0:
        return CLEAN
    return FOUND if done.returncode == _TYPOS_FOUND else ERRORED


def main(argv: list[str] | None = None) -> int:
    """Check the tree at the working directory; ``--write`` fixes the unambiguous findings first."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.spelling', description=__doc__.splitlines()[0])
    parser.add_argument('--write', action='store_true', help='fix every unambiguous finding in place')
    parser.add_argument('paths', nargs='*', help='only these tracked files, relative to the checkout (default: all)')
    parsed = parser.parse_args(argv)
    return check(Path.cwd(), handle=sys.stdout, write=parsed.write, paths=parsed.paths)


if __name__ == '__main__':
    raise SystemExit(main())

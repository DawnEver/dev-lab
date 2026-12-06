"""Format the staged Python with ``ruff format`` and restage it -- only what was staged, never an unstaged edit.

``python -m dev_lab.dev.formatrestage <path>...`` -- a pre-commit row (``pass_files``) hands it the staged paths.
Every named file must be FULLY staged (its worktree bytes equal its index bytes): a partially staged file is
refused by name, at its first unstaged line, and nothing is formatted, because restaging it would commit the edit
the author kept out. Otherwise ruff formats the named files (``--force-exclude``, so the repo's own exclusions
hold) and each file it rewrote is ``git add``-ed again; no other path is touched.

The family's per-file checks report and never rewrite (:mod:`dev_lab.dev.filechecks`); this row is the one
deliberate rewriter, safe because the bytes it rewrites are exactly the bytes already under review.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from typing import Final

from lab_commons.log import emit

__all__ = ['main']

_GIT: Final = shutil.which('git') or 'git'
_HUNK: Final = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)', re.MULTILINE)


def _git(*args: str) -> str:
    return subprocess.run([_GIT, *args], check=True, capture_output=True, text=True).stdout


def _unstaged(paths: Sequence[str]) -> list[str]:
    """The named paths whose worktree differs from the index."""
    return _git('diff', '--name-only', '--', *paths).split() if paths else []


def _first_line(path: str) -> int:
    match = _HUNK.search(_git('diff', '-U0', '--', path))
    return max(int(match.group(1)), 1) if match else 1


def main(argv: Sequence[str] | None = None) -> int:
    """``0`` formatted and restaged (or nothing to do), ``1`` a partially staged file refused, else ruff's exit."""
    paths = list(sys.argv[1:] if argv is None else argv)
    partial = _unstaged(paths)
    if partial:
        for path in partial:
            emit(f'{path}:{_first_line(path)}: partially staged -- its worktree holds edits the index does not')
        named = ' '.join(partial)
        emit(
            f'door: stage the whole file (`git add {named}`) or revert the unstaged edit '
            f'(`git restore {named}`), then commit again; formatting would restage the unstaged edit'
        )
        return 1
    if not paths:
        return 0
    ruff = subprocess.run([sys.executable, '-m', 'ruff', 'format', '--force-exclude', '--quiet', *paths], check=False)
    if ruff.returncode:
        emit(f'door: fix what ruff format reported above (`{sys.executable} -m ruff format {" ".join(paths)}`)')
        return ruff.returncode
    rewritten = _unstaged(paths)
    if rewritten:
        _git('add', '--', *rewritten)
        emit(f'formatrestage: ruff formatted and restaged {" ".join(rewritten)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

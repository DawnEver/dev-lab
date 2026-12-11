"""ONE PUBLISHED GOAL FILE PER REPO (U-GOAL-FILE, PROPOSED).

A session's goal was long text pasted into its prompt, a copy per session that drifted. The repo now declares ONE
versioned goal file, once, in ``pyproject.toml``::

    [tool.dev_lab.goal]
    path = "docs-src/goal.md"   # repo-relative

and a session's goal is just ``follow <path>``. The door::

    python -m dev_lab.dev.goal show   # print the goal file
    python -m dev_lab.dev.goal path   # print the one-line goal: ``follow <path>``

Exit 0, or 1 when the repo declares no goal or the declared file is missing (the refusal names its door).
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ['GoalMissing', 'declared', 'main']

DOOR: Final = 'python -m dev_lab.dev.goal show'


class GoalMissing(LookupError):
    """The repo declares no goal file, or the declared one is absent."""


def _pyproject(cwd: Path) -> Path:
    for folder in (cwd, *cwd.parents):
        if (found := folder / 'pyproject.toml').is_file():
            return found
    msg = f'no pyproject.toml at or above {cwd}. Door: run {DOOR} inside a family repo'
    raise GoalMissing(msg)


def declared(cwd: Path) -> tuple[Path, str]:
    """``(repo root, repo-relative goal path)`` of the repo holding *cwd*; :class:`GoalMissing` names the door."""
    manifest = _pyproject(cwd)
    table = tomllib.loads(manifest.read_text(encoding='utf-8')).get('tool', {}).get('dev_lab', {}).get('goal', {})
    path: object = cast('dict[str, object]', table).get('path') if isinstance(table, dict) else None
    if not isinstance(path, str) or not path:
        msg = f'{manifest} declares no goal file. Door: declare [tool.dev_lab.goal] path = "<repo-relative file>"'
        raise GoalMissing(msg)
    if not (manifest.parent / path).is_file():
        msg = f'the declared goal file {path} is missing under {manifest.parent}. Door: write it, or fix the path'
        raise GoalMissing(msg)
    return manifest.parent, path


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """``show`` prints the goal file, ``path`` prints ``follow <path>``."""
    words = list(sys.argv[1:] if argv is None else argv)
    if words not in (['show'], ['path']):
        emit('usage: python -m dev_lab.dev.goal {show | path}', err=True)
        return 2
    try:
        root, path = declared(cwd or Path.cwd())
    except GoalMissing as missing:
        emit(f'[goal] {missing}', err=True)
        return 1
    emit((root / path).read_text(encoding='utf-8').rstrip() if words == ['show'] else f'follow {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

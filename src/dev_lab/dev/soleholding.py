"""WHAT ONLY THIS TREE HOLDS: a repository's own reader is asked before a worktree goes with its ``output/``.

A removed worktree takes its ``output/`` with it, because what stands there is made again. Not all of it: an imported
original file is named by a tracked lock and stays on the host until its owner sends it, so its one copy may lie in one
tree. Measured 2027-01-01: a locked drawing went with its tree, and only the sender's own copy brought it back.

Which files those are is the repository's knowledge, so it declares the reader and how a line of its answer reads::

    [tool.dev_lab.worktrees]
    sole_holding = { ask = ["python", "-m", "app", "data", "upload", "--dry-run"], names = "this host holds it" }

The command runs in the tree, ``python`` being the tree's interpreter, else the main checkout's. Each line that carries
*names* is a file only this tree holds: the tree is kept and the lines are shown, the reader's own door in them. A
reader that fails or does not answer proves nothing, so the tree is kept then too. Nothing is ever sent from here.
"""

from __future__ import annotations

import subprocess
import tomllib
from typing import TYPE_CHECKING, Any, Final, cast

import lab_commons.launch as _door

from dev_lab.dev.family import declared_table
from dev_lab.dev.harness import child_env
from dev_lab.dev.venvpath import checkout_interpreter, current_os_name

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['ASK_S', 'declared_reader', 'sole_holding']

#: How long the reader may take: it lists a remote store once.
ASK_S: Final = 300.0
#: How many of the reader's lines a kept line shows before it counts the rest.
_SHOWN: Final = 3
_KEY: Final = 'sole_holding'


def declared_reader(main: Path) -> tuple[tuple[str, ...], str] | None:
    """The reader of checkout *main* and the words that mark a line of its answer; ``None`` when it declares none."""
    manifest = main / 'pyproject.toml'
    if not manifest.is_file():
        return None
    table: dict[str, Any] = declared_table(tomllib.loads(manifest.read_text(encoding='utf-8')), 'worktrees', {})
    if (given := table.get(_KEY)) is None:
        return None
    row = cast('dict[str, Any]', given) if isinstance(given, dict) else {}
    ask, names = row.get('ask'), row.get('names')
    listed = isinstance(ask, list) and bool(ask) and all(isinstance(one, str) and one for one in cast('list[Any]', ask))
    if not listed or not isinstance(names, str) or not names:
        msg = f'[tool.dev_lab.worktrees] {_KEY} in {manifest} needs ask = [<command>, ...] and names = "<words>"'
        raise ValueError(msg)
    return tuple(cast('list[str]', ask)), names


def sole_holding(main: Path, tree: Path) -> str:
    """Why *tree* must stay: the files only it holds, or the reader that did not answer; ``''`` when it may go."""
    declared = declared_reader(main)
    if declared is None or not (tree / 'output').is_dir():
        return ''
    ask, names = declared
    argv = list(ask)
    try:
        argv[0] = _interpreter(tree, main) if argv[0] == 'python' else argv[0]
        done = _door.run(
            argv,
            cwd=tree,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=ASK_S,
            check=False,
            env=child_env({'PYTHONIOENCODING': 'utf-8'}),
        )
    except (OSError, subprocess.TimeoutExpired) as failed:
        return _unanswered(argv, str(failed))
    if done.returncode:
        last = (done.stderr or done.stdout or '').strip().splitlines()[-1:]
        return _unanswered(argv, f'exit {done.returncode}{f": {last[0][:200]}" if last else ""}')
    found = [line.strip().strip(',') for line in done.stdout.splitlines() if names in line]
    more = f' and {len(found) - _SHOWN} more' if len(found) > _SHOWN else ''
    return f'the only holder of a file -- {len(found)}: {"; ".join(found[:_SHOWN])}{more}' if found else ''


def _interpreter(tree: Path, main: Path) -> str:
    try:
        return str(checkout_interpreter(tree, os_name=current_os_name()))
    except FileNotFoundError:  # a tree without an environment of its own: the same reader, still run in the tree
        return str(checkout_interpreter(main, os_name=current_os_name()))


def _unanswered(argv: list[str], why: str) -> str:
    return f'what only this tree holds is unknown -- its reader did not answer ({why}). Door: {" ".join(argv)}'


# ORIGINAL: 2027-01-01, a locked original whose one copy lay in a removed worktree
__provenance__ = ('original',)

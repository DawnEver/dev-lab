"""OWNER-DAG parses a repo's Python with THAT REPO's interpreter, never with whichever one runs dev-lab.

A file's imports are read by :mod:`ast` in the running process, so syntax newer than the running interpreter (PEP 758
``except A, B:`` under ``requires-python >=3.14``) reads as "does not parse" and is refused as a tree fault it is not.
When the running interpreter does not fit the judged repo's ``requires-python``, the judgment runs again on the
repo's own current interpreter (:func:`dev_lab.dev.venvpath.checkout_interpreter`) and its refusals are returned;
a repo with no fitting interpreter is refused by name with its door, never judged on the wrong one.
"""

from __future__ import annotations

import json
import platform
import subprocess
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev.bounded import run_bounded  # pyright: ignore[reportUnknownVariableType]
from dev_lab.dev.githooks.fitting import fits, requires_python
from dev_lab.dev.venvpath import checkout_interpreter, current_os_name

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['JSON_FLAG', 'elsewhere', 'runs_here']

#: The ``python -m dev_lab.dev.ownerdag`` flag printing the refusals as one JSON value (a list, or null: undeclared).
JSON_FLAG: Final = '--json'
_TIMEOUT_S: Final = 600


def runs_here(root: Path) -> bool:
    """Whether the running interpreter fits *root*'s ``requires-python``, so it may parse *root*'s Python."""
    return fits(platform.python_version(), requires_python(root))


def elsewhere(root: Path, rule: str) -> list[str] | None:
    """*rule*'s refusals over *root* judged on *root*'s own interpreter (``None``: undeclared there), else why not."""
    spec = requires_python(root)
    running = f'the running Python {platform.python_version()} does not fit {root.name} requires-python {spec!r}'
    try:
        python = checkout_interpreter(root, os_name=current_os_name())
    except FileNotFoundError as why:
        return [f'{rule}: {running}, and {why}']
    try:
        done = cast('subprocess.CompletedProcess[str]', run_bounded(
            [str(python), '-m', 'dev_lab.dev.ownerdag', JSON_FLAG],
            cwd=root, text=True, encoding='utf-8', timeout=_TIMEOUT_S,
        ))  # fmt: skip
        found: object = json.loads(done.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as why:
        return [f'{rule}: {running}; judging on {python} failed ({type(why).__name__}: {why}) -- dep --sync it']
    return [str(line) for line in cast('list[object]', found)] if isinstance(found, list) else None

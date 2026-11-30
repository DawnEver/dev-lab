"""The door out of each failed verify STEP: one summary line per failure, a step's remedy else where its output is.

Split from :mod:`dev_lab.dev.verify` (its command) by concept: what a red tells its reader to do next.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from dev_lab.dev._hook_shim import INSTALL_COMMAND
from dev_lab.dev.hook_install import HOOKS_STEP

__all__ = ['STEP_REMEDIES', 'failure_lines']


#: The door out of each failed STEP (a test node's own output is in the log). 2026-11-13: ``failed: hooks-installed``
#: said nothing of why or what to do.
STEP_REMEDIES: Final = {
    HOOKS_STEP: f'no live hook shim in this checkout -- run: {INSTALL_COMMAND}',
    'ruff check .': 'lint findings -- run: ruff check --fix . (then fix what it cannot)',
    'ruff format --check .': 'unformatted files -- run: ruff format .',
    'typos': 'non-US or misspelled words -- run: python -m dev_lab.dev.spelling --write (then fix what it cannot)',
}


def failure_lines(failures: tuple[str, ...], log: Path) -> list[str]:
    """One summary line per failure: a step's remedy, else where its output is (the run's log)."""
    return [
        f'  failed: {failure} -- {STEP_REMEDIES.get(failure) or f"its output: {Path(log).as_posix()}"}'
        for failure in failures
    ]

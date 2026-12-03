"""The DIVERGED door of :mod:`dev_lab.dev.netverb`: how far a checkout parted from its upstream, and what joins them.

A divergence is the one give-up no retry clears and whose door depends on WHICH checkout diverged: the tasks
ledger merges through its publisher, every other checkout through ``forge sync``. Reading that takes git and the
ledger, which the retry machinery itself never needs, so it lives here.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.taskledger import ledger

__all__: Final = ('diverged_door', 'repo_of')


def repo_of(command: Sequence[str], cwd: Path) -> Path:
    """The repository a git *command* runs in: its ``-C <path>`` (relative to *cwd*), else *cwd*."""
    words = list(command)
    return cwd / words[words.index('-C') + 1] if '-C' in words[:-1] else cwd


def diverged_door(repo: Path) -> str:
    """The line naming how far *repo* diverged from its upstream and the door that joins them.

    The tasks ledger (:func:`dev_lab.dev.taskledger.ledger`) is append-only history its publisher merges
    (:mod:`dev_lab.dev.taskpublish`); any other checkout merges integration through ``forge sync``.
    """
    done = _door.run(
        [shutil.which('git') or 'git', '-C', str(repo), 'rev-list', '--left-right', '--count', 'HEAD...@{upstream}'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,
    )  # fmt: skip
    ahead, _, behind = done.stdout.strip().partition('	')
    said = f'{ahead} ahead, {behind} behind its upstream' if behind else 'ahead of and behind its upstream'
    try:
        tasks = ledger().resolve() == repo.resolve()
    except LookupError, OSError:
        tasks = False
    door = (
        'python -m dev_lab.dev.taskpublish  (the tasks ledger: it merges origin into the append-only history, '
        'then pushes)'
        if tasks
        else f'python -m dev_lab.dev.forge sync  (from {repo.as_posix()})'
    )
    return f'diverged: {repo.as_posix()} is {said}; no fast-forward or retry joins them.\nDoor: {door}'

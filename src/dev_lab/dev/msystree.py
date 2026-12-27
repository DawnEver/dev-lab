"""THE PROCESS TREE GIT BASH KEEPS, laid over the one Windows reports.

Git Bash's runtime replaces a process on ``exec`` by starting a NEW Windows process and ending the old one, and
``bash -c 'a; b'`` execs its last command. Windows then shows a child whose parent is dead, though the ``timeout`` above
it still waits for it, and an environment read from outside shows none of the variables bash passed on. Measured
2026-12-22: the reaper stopped a live session's check inside its own ``timeout 45m`` twice. The runtime's own table
(``ps -l``) still names the parent.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from lab_commons.census import Process

__all__ = ['msys_parents', 'parsed', 'rejoined']

_TIMEOUT_S: Final = 20.0
#: The leading columns of ``ps -l``: PID PPID PGID WINPID.
_COLUMNS: Final = 4
#: A program of a Git Bash installation: its own ``usr/bin`` holds the ``ps`` that knows it.
_RUNTIME: Final = re.compile(r'(.*[\\/]usr[\\/]bin)[\\/][^\\/]+$', re.IGNORECASE)


def _tables(census: Iterable[Process]) -> set[Path]:
    """The ``ps`` beside each Git Bash program *census* holds: two installations keep two tables."""
    found = (_RUNTIME.match(one.executable) for one in census)
    return {Path(one.group(1)) / 'ps.exe' for one in found if one is not None}


def parsed(listed: str) -> dict[int, int]:
    """``{Windows pid: its parent's Windows pid}`` of one ``ps -l`` listing; a parent it does not list is left out."""
    rows: dict[int, tuple[int, int]] = {}
    for line in listed.splitlines():
        words = line.split()
        if words and not words[0].isdigit():  # a status letter (``S``, ``I``, ``O``), or the header
            words = words[1:]
        if len(words) > _COLUMNS and all(one.isdigit() for one in words[:_COLUMNS]):
            rows[int(words[0])] = (int(words[1]), int(words[3]))
    return {own: rows[parent][1] for parent, own in rows.values() if parent in rows}


def msys_parents(census: Iterable[Process]) -> dict[int, int] | None:
    """:func:`parsed` of every Git Bash that runs a process of *census*; ``None`` when one of them did not answer.

    Empty off Windows and where no Git Bash runs. ``None`` is no "nothing has a parent": 2026-12-27, a table that did
    not answer was read as empty, and two scripts of a live session were stopped, one between two commits.
    """
    if os.name != 'nt':
        return {}
    parents: dict[int, int] = {}
    for ps in _tables(census):
        try:
            done = _door.run([str(ps), '-l'], capture_output=True, text=True, encoding='utf-8', errors='replace',
                             check=False, timeout=_TIMEOUT_S)  # fmt: skip
        except OSError, subprocess.TimeoutExpired:
            return None
        if done.returncode or not done.stdout.strip():
            return None
        parents |= parsed(done.stdout)
    return parents


def rejoined(census: Iterable[Process], parents: Mapping[int, int]) -> tuple[Process, ...]:
    """*census* with each process whose Windows parent is gone put under the live one *parents* names."""
    rows = tuple(census)
    live = {one.pid for one in rows}
    return tuple(
        replace(one, ppid=parents[one.pid]) if one.ppid not in live and parents.get(one.pid) in live else one
        for one in rows
    )


# ORIGINAL: 2026-12-22, the parent Git Bash knows and Windows does not
__provenance__ = ('original',)

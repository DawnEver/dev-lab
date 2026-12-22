"""THE PROCESS TREE GIT BASH KEEPS, laid over the one Windows reports.

Git Bash's runtime replaces a process on ``exec`` by starting a NEW Windows process and ending the old one, and
``bash -c 'a; b'`` execs its last command. Windows then shows a child whose parent is dead, though the ``timeout`` above
it still waits for it, and an environment read from outside shows none of the variables bash passed on. Measured
2026-12-22: the reaper stopped a live session's check inside its own ``timeout 45m`` twice. The runtime's own table
(``ps -l``) still names the parent.
"""

from __future__ import annotations

import os
import shutil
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


def _ps() -> Path | None:
    git = shutil.which('git')
    homes = Path(git).resolve().parents if git else ()
    return next((ps for home in homes if (ps := home / 'usr' / 'bin' / 'ps.exe').is_file()), None)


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


def msys_parents() -> dict[int, int]:
    """:func:`parsed` of this machine's Git Bash; empty off Windows, without one, or when it cannot answer."""
    if os.name != 'nt' or (ps := _ps()) is None:
        return {}
    try:
        done = _door.run([str(ps), '-l'], capture_output=True, text=True, encoding='utf-8', errors='replace',
                         check=False, timeout=_TIMEOUT_S)  # fmt: skip
    except OSError, subprocess.TimeoutExpired:
        return {}
    return parsed(done.stdout)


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

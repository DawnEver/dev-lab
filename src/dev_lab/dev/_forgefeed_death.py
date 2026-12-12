"""HEARER-DIED: the machine hearer's unplanned death, read from what it left behind and said at the next prompt.

A hearer that ends on its own terms leaves no trace: a yield (:data:`dev_lab.dev.forgefeed.YIELDED`) or a lost
singleton race releases ``lock.json`` and writes no crash. Two other ends were SILENT (v1 #705 c170759, 2026-12-09:
twice in a day a workstation's hearer was gone and only quiet monitors showed it):

* KILLED -- a signal, ``TerminateProcess``, a reaper: no ``finally`` runs, so ``lock.json`` still names a pid that no
  longer runs (:func:`~dev_lab.dev.forgefeedstatus.alive`).
* RAISED -- an exception: the lock is released, and ``crash.json`` records the error after the last beat.

:func:`death` reads both; the UserPromptSubmit hook (``forgefeed inbox``) says it as ``HEARER-DIED: <cause>; re-arm:
<command>`` until a hearer runs again.
"""

from __future__ import annotations

import time
from typing import Final, cast

from dev_lab.dev.forgefeedstatus import alive, beat_path, lock_path, running, start_door
from dev_lab.dev.forgethreads import read_json

__all__ = ['WALL', 'death']

#: The wall's name, the first word of its line.
WALL: Final = 'HEARER-DIED'


def _when(at: object, now: float) -> str:
    return f'{now - float(at):.0f} s ago' if isinstance(at, int | float) else 'at an unrecorded time'


def death(now: float | None = None) -> str | None:
    """``HEARER-DIED: <cause>; re-arm: <command>`` when the hearer died other than by its own end; else ``None``."""
    if running():
        return None
    clock = time.time() if now is None else now
    held = cast('dict[str, object]', read_json(lock_path()))
    beat = cast('dict[str, object]', read_json(beat_path()))
    crash = cast('dict[str, object]', read_json(beat_path().with_name('crash.json')))
    last = beat.get('at')
    if held.get('pid') is not None and not alive(held):
        cause = (
            f'the hearer (pid {held["pid"]}) was killed -- it never released its lock (a signal, TerminateProcess or a '
            f'reaper); last tick {_when(last, clock)}'
        )
    elif isinstance(crash.get('at'), int | float) and (
        not isinstance(last, int | float) or float(cast('float', crash['at'])) >= last
    ):
        cause = f'the hearer raised {crash.get("error")} {_when(crash["at"], clock)}'
    else:
        return None
    return f'{WALL}: {cause}; re-arm: {start_door()}'

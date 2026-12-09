"""THE TICK FIRST ASKS WHETHER THE CLUSTER IS SLOW, and skips itself with the reason when it is (PROPOSED 2026-12-08).

Measured that week: Ada's GPFS was slow for every user and two verification accounts' 15-minute ticks were very
likely part of the load -- every tick fetches, checks locks, sweeps run trees and reads the quota, all on the shared
filesystem. A tick that adds that load to a filesystem already struggling helps nobody: its own steps crawl into
the wall and the next tick finds it still holding the lock.

So before any refresh the tick takes two CHEAP readings, each against a declared ``[schedule]`` line:

* ``slow_stat`` (a duration, default :data:`DEFAULT_SLOW_STAT`): how long a metadata round trip on the shared
  filesystem takes -- a ``stat`` of the home and the declared root and a listing of the root (a few entries). A
  healthy GPFS answers in milliseconds; seconds mean the metadata servers are queued.
* ``slow_load`` (a number, default :data:`DEFAULT_SLOW_LOAD`): the login node's one-minute load per CPU. ``0``
  turns this reading off (a node whose load says nothing about the filesystem).

Either line crossed SKIPS THE TICK, exit 0, with one line in the tick's log naming the reading, its line and the key
to change -- the record of why nothing ran. The next tick reads again; nothing is lost but one period.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, NamedTuple

from lab_commons import quantity

__all__ = ['DEFAULT_SLOW_LOAD', 'DEFAULT_SLOW_STAT', 'Lines', 'lines', 'slow']

#: ``[schedule] slow_stat`` when undeclared, seconds: a metadata round trip slower than this skips the tick.
DEFAULT_SLOW_STAT: Final = 2.0
#: ``[schedule] slow_load`` when undeclared: a one-minute login load per CPU above this skips the tick.
DEFAULT_SLOW_LOAD: Final = 2.0


class Lines(NamedTuple):
    """The two declared lines: ``slow_stat`` in seconds and ``slow_load`` per CPU (``0``: no load read)."""

    stat: float
    load: float


def lines(schedule: Mapping[str, Any], where: str = '[schedule]') -> Lines:
    """The two declared lines of *schedule*; a value that is not a duration / a non-negative number refused by name."""
    stat = DEFAULT_SLOW_STAT
    if 'slow_stat' in schedule:
        stat = quantity.parse(f'{where} slow_stat', schedule['slow_stat'], 'duration', positive=True)
    load = schedule.get('slow_load', DEFAULT_SLOW_LOAD)
    if isinstance(load, bool) or not isinstance(load, int | float) or load < 0:
        msg = f'{where} slow_load = {load!r}: declare a load per CPU such as 2.0, or 0 to read no load'
        raise ValueError(msg)
    return Lines(stat, float(load))


def _metadata(home: Path, root: Path) -> None:
    for path in (home, root):
        path.stat()
    with os.scandir(root) as entries:
        for _ in zip(range(8), entries, strict=False):
            pass


def _load() -> float | None:
    if sys.platform == 'win32':  # no load average here: nothing to judge
        return None
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except AttributeError, OSError:  # no load average here (Windows): nothing to judge
        return None


def slow(
    home: Path,
    root: Path,
    limits: Lines,
    *,
    probe: Callable[[Path, Path], None] = _metadata,
    load: Callable[[], float | None] = _load,
    clock: Callable[[], float] = time.perf_counter,
) -> str:
    """Why this tick should not run now (``''``: the cluster answers in time). A probe that fails is a reason too."""
    stat_line, load_line = limits
    start = clock()
    try:
        probe(home, root)
    except OSError as failed:
        return f'a stat of {home} / {root} failed ({failed}): the shared filesystem is not answering'
    took = clock() - start
    if took > stat_line:
        return (
            f'a stat of the home and root took {took:.2f} s > [schedule] slow_stat {stat_line:g} s: '
            'the shared filesystem is slow'
        )
    if load_line and (per_cpu := load()) is not None and per_cpu > load_line:
        return f'the login node load is {per_cpu:.2f} per CPU > [schedule] slow_load {load_line:g}'
    return ''


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

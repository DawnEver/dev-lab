"""THE SERVE'S TIDY, ONCE PER PERIOD: the artifact cleanup and the full retention pass, never every tick.

Ada 2026-12-02: both accounts' ticks hit their 40 min wall, one read at the wall in "tidying runs and storage", and
a 15 min cron skipped two of every three slots behind the held lock. The quota guard before a claim
(:func:`dev_lab.dev.forgeservesteps.guard_quota`) still runs every tick.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

from lab_commons.hpc.account import ClusterAccount

from dev_lab.dev import retention
from dev_lab.dev.forgealarm import Alarm
from dev_lab.dev.forgeservesteps import retain_storage, tidy_runs
from dev_lab.dev.forgework import Client
from dev_lab.dev.gitdirs import common_dir
from dev_lab.dev.tickholder import phase

__all__ = ['TIDY_EVERY', 'tidy_due', 'tidy_when_due']

#: How often a host's artifact cleanup and full retention pass run (:func:`tidy_due`): work no verdict waits on.
TIDY_EVERY: Final = timedelta(hours=1)
_TIDIED: Final = 'lab-serve-tidied'


def tidy_due(root: Path, *, now: datetime, every: timedelta = TIDY_EVERY) -> bool:
    """Whether *root*'s tidy is due -- none in the last *every* -- stamping *now* when it is.

    Ada 2026-12-02: the tidy ran every tick inside the tick's lock and ticks hit their wall in it. The stamp is kept
    in *root*'s git directory, never in its tree; a root without one is always due.
    """
    if (shared := common_dir(root)) is None:
        return True
    stamp = shared / _TIDIED
    with contextlib.suppress(OSError, ValueError):
        if now - datetime.fromisoformat(stamp.read_text(encoding='utf-8').strip()) < every:
            return False
    with contextlib.suppress(OSError):
        stamp.write_text(now.isoformat(), encoding='utf-8')
    return True


def tidy_when_due(
    root: Path,
    client: Callable[[Path], Client],
    repo: str,
    retain: Callable[..., retention.Freed | None],
    *,
    seat: ClusterAccount | None,
    who: str,
    now: datetime,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """The artifact cleanup and the full retention pass, once per :data:`TIDY_EVERY` (:func:`tidy_due`).

    The quota guard before a claim (:func:`guard_quota`) still runs every tick, so a host near its quota is never
    left waiting for this period.
    """
    if not tidy_due(root, now=now):
        return
    phase('tidying runs and storage')
    tidy_runs(root, client, repo, seat=seat, say=say, alarm=alarm)
    retain_storage(root, repo, retain, cluster=seat is not None, who=who, say=say, alarm=alarm)

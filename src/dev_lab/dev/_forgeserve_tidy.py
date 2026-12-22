"""THE SERVE'S TIDY, ONCE PER PERIOD: the artifact cleanup and the full retention pass, never every tick.

Ada 2026-12-02: both accounts' ticks hit their 40 min wall, one read at the wall in "tidying runs and storage", and
a 15 min cron skipped two of every three slots behind the held lock.

A TIDY THAT OVERRAN WAITS ITS PERIOD LIKE ANY OTHER. It was left unmarked to resume at the next tick, but a pass has
nothing to resume from: it scans the whole account again. Ada 2026-12-22: a scan of 751-816 s against a slice of 600 s
was never marked, so it ran in every tick, deleted nothing, and the account gathered no finished run meanwhile. What
an overrun leaves is no danger: the quota guard before a claim
(:func:`dev_lab.dev.forgeservesteps.guard_quota`) still runs every tick.
"""

from __future__ import annotations

import contextlib
import json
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
from dev_lab.dev.quotawatch import FULL
from dev_lab.dev.tickholder import phase

__all__ = ['GUARD_REST', 'TIDY_EVERY', 'TIDY_SLICE', 'mark_tidied', 'rested', 'tidy_due', 'tidy_when_due']

#: How often a host's artifact cleanup and full retention pass run (:func:`tidy_due`): work no verdict waits on.
TIDY_EVERY: Final = timedelta(hours=6)
#: How long one tick's tidy may run before it stops between items, the rest left to the next period. WHY 10 min:
#: the tick runs it after serving, inside a 40 min wall a 15 min cron re-enters; a tidy of 1256 s (Ada 2026-12-02)
#: ran the tick into its wall and held the lock past two cron slots.
TIDY_SLICE: Final = timedelta(minutes=10)
_TIDIED: Final = 'lab-serve-tidied'
#: How long the quota guard rests after a pass that freed nothing (:func:`rested`): the same scan minutes later finds
#: the same. Ada 2026-12-22: at 86 % of its files an account scanned 240 s in every 15 min tick and freed nothing.
GUARD_REST: Final = timedelta(hours=1)
_GUARDED: Final = 'lab-serve-guarded'


def tidy_due(root: Path, *, now: datetime, every: timedelta = TIDY_EVERY) -> bool:
    """Whether *root*'s tidy is due -- none ran in the last *every* (:func:`mark_tidied`).

    Ada 2026-12-02: the tidy ran every tick inside the tick's lock and ticks hit their wall in it. The stamp is kept
    in *root*'s git directory, never in its tree; a root without one is always due.
    """
    if (shared := common_dir(root)) is None:
        return True
    with contextlib.suppress(OSError, ValueError):
        if now - datetime.fromisoformat((shared / _TIDIED).read_text(encoding='utf-8').strip()) < every:
            return False
    return True


def mark_tidied(root: Path, *, now: datetime) -> None:
    """Stamp that *root*'s tidy ran at *now*; a root without a git directory keeps no stamp."""
    if (shared := common_dir(root)) is not None:
        with contextlib.suppress(OSError):
            (shared / _TIDIED).write_text(now.isoformat(), encoding='utf-8')


def rested(
    root: Path, retain: Callable[..., retention.Freed | None], *, clock: Callable[[], datetime]
) -> Callable[..., retention.Freed | None]:
    """*retain* for the quota guard: a pass that freed nothing answers for the next :data:`GUARD_REST` as well.

    Its finding is repeated, so the storage alarm stands while it rests. A pass that freed anything, found the usage
    under the pressure line (``None``) or found it at the refuse line rests nothing. Without a git directory there is
    no stamp and no rest.
    """
    shared = common_dir(root)
    stamp = shared / _GUARDED if shared is not None else None

    def guarded(*args: object, **kw: object) -> retention.Freed | None:
        now = clock()
        if stamp is not None:
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                told = json.loads(stamp.read_text(encoding='utf-8'))
                if now - datetime.fromisoformat(told['at']) < GUARD_REST:
                    return retention.Freed(0, 0, over=True, alarm=told['alarm'], watch=told['watch'])
        done = retain(*args, **kw)
        if stamp is not None:
            with contextlib.suppress(OSError):
                full = done is not None and done.watch.startswith(FULL)
                if done is not None and done.over and not (full or done.freed_files or done.freed_bytes):
                    said = {'at': now.isoformat(), 'alarm': done.alarm, 'watch': done.watch}
                    stamp.write_text(json.dumps(said), encoding='utf-8')
                else:
                    stamp.unlink(missing_ok=True)
        return done

    return guarded


def tidy_when_due(
    root: Path,
    client: Callable[[Path], Client],
    repo: str,
    retain: Callable[..., retention.Freed | None],
    *,
    seat: ClusterAccount | None,
    who: str,
    clock: Callable[[], datetime],
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
    slice_: timedelta = TIDY_SLICE,
) -> None:
    """The artifact cleanup and the full retention pass, once per :data:`TIDY_EVERY`, within :data:`TIDY_SLICE`.

    Past its slice each step stops between items, and the rest waits for the next period (module docstring). The
    quota guard before a claim (:func:`guard_quota`) still runs every tick, so a host near its quota is never left
    waiting for this period.
    """
    start = clock()
    if not tidy_due(root, now=start):
        return
    phase('tidying runs and storage')

    def spent() -> bool:
        return clock() - start >= slice_

    tidy_runs(root, client, repo, seat=seat, say=say, alarm=alarm, spent=spent)
    if not spent():
        retain_storage(root, repo, retain, cluster=seat is not None, who=who, say=say, alarm=alarm, spent=spent)
    if spent():
        took = (clock() - start).total_seconds()
        say(f'[serve] tidy stopped at its slice after {took:.0f} s; what it left waits {TIDY_EVERY}')
    mark_tidied(root, now=clock())

"""THE HOUSEKEEPING OF A CLUSTER SERVE RUNS BESIDE ITS TURN: no run waits for a clean-up to take its next step.

One turn did everything in one queue. Measured 2027-01-02 on a verification account: of a turn of 40 minutes,
advancing every run in flight took 4; the landing took 5, the storage tidy 19, the sweep of branches and prompts 12.
Each step of a run (its preparation ended, its tests ended, a retry is due) is met by a turn, so a run of 35 minutes of
tests stood for 3 hours, and the account held a tenth of its cores.

So a cluster serve STARTS the housekeeping (:func:`start`: ``python -m dev_lab.dev.forgekeep``) in a process
of its own and goes on
to claim and advance. That process is bounded and named as a turn is (:func:`dev_lab.dev.hpcaccount.tickwall.locked`):
its own lock, a holder record with its phase, a wall. One that still runs is left alone, and the turn says so. The pass
itself is :func:`housekeeping`, in the order the turn had: what is ready lands, the tidy when it is due, the elected
poller's sweep, and what every host runs. A box's serve, which no cron re-enters, keeps the steps in its own pass.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.config import section
from lab_commons.hpc.account import ClusterAccount
from lab_commons.log import emit

from dev_lab.dev import retention, tickholder
from dev_lab.dev._forgeserve_tidy import tidy_when_due
from dev_lab.dev.backgroundrun import common_dir
from dev_lab.dev.forge import NoCredential, fetch_origin
from dev_lab.dev.forgealarm import Alarm, sound
from dev_lab.dev.forgeclaim import this_machine, this_seat
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehosts import HostCard, card_host, read_cards, serving_cards
from dev_lab.dev.forgelandfirst import land_first
from dev_lab.dev.forgememo import remembering
from dev_lab.dev.forgeoutbox import unprompted_client
from dev_lab.dev.forgepoller import POLL_LEASE_TICKS, polls
from dev_lab.dev.forgeservesteps import every_host, exit_on_sigterm, host_failure, repo_wide
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.spec import schedule_tick
from dev_lab.dev.hpcaccount.tickwall import locked, within
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.servelock import held
from dev_lab.dev.tickholder import phase
from dev_lab.dev.worktreeplace import work_root

__all__ = ['WALL_S', 'bounded', 'housekeeping', 'main', 'start', 'sweep']

#: How long one housekeeping may run: a tidy and a sweep measured 45 minutes together (2027-01-02), and no run waits.
WALL_S: Final = 90 * 60.0
_LOCK: Final = 'lab-serve-keep.lock'
#: The pass itself, run by the process that holds the lock and the wall.
_INSIDE: Final = '--pass'


def _argv(*flags: str) -> list[str]:
    return [sys.executable, '-P', '-m', 'dev_lab.dev.forgekeep', *flags]


def start(root: Path, *, spawn: Callable[..., Any] = _door.popen) -> str:
    """Start *root*'s housekeeping in its own process, unless one still runs; the line that says which.

    The child inherits stdout and stderr (its lines land in the turn's log) and no other descriptor, so it never holds
    the turn's lock.
    """
    lock = common_dir(root) / _LOCK
    with held(lock) as free:
        if not free:
            now = tickholder.read(tickholder.record_of(lock))
            return '[keep] the housekeeping still runs: ' + (tickholder.describe(now) if now else 'no record of it')
    child = spawn(_argv(), cwd=root, stdin=subprocess.DEVNULL, close_fds=True, start_new_session=os.name != 'nt')
    return f'[keep] housekeeping beside this turn (pid {child.pid})'


def bounded(root: Path, *, run: Callable[..., Any] = within, wall_s: float = WALL_S) -> int:
    """The pass, in a child, under the housekeeping's lock and wall; its exit code."""
    return locked(
        common_dir(root) / _LOCK,
        f'{root.name} housekeeping',
        wall_s,
        lambda wall: run(_argv(_INSIDE), cwd=root, wall=wall).returncode,
    )


def sweep(
    root: Path,
    client: Callable[[Path], Client],
    repo: str,
    cards: Sequence[HostCard],
    *,
    host: str,
    ttl: timedelta,
    clock: Callable[[], datetime],
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """The elected poller's repo-wide passes, then what every host runs, poller or not."""
    phase('the poller sweep')
    if polls(client(root), host, ttl, say):
        repo_wide(root, repo, remembering(client), host, cards, clock=clock, say=say, alarm=alarm)
    every_host(root, repo, client(root), say=say, alarm=alarm, host=host)


def housekeeping(
    root: Path,
    client: Callable[[Path], Client],
    *,
    seat: ClusterAccount | None,
    host: str,
    ttl: timedelta,
    fetch: Callable[[Path], None] = fetch_origin,
    retain: Callable[..., retention.Freed | None] = retention.serve_pass,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    say: Callable[[str], None] = emit,
    alarm: Callable[[Alarm], object] = sound,
) -> None:
    """Land what is ready, tidy when due, sweep (the module docstring)."""
    repo = origin_url(root)
    land_first(root, client(root), host=host, ttl=ttl, fetch=fetch, say=say)
    tidy_when_due(root, client, repo, retain, seat=seat, who=host, clock=clock, say=say, alarm=alarm)
    cards, _unbound = serving_cards(root, read_cards(client(root)))
    sweep(root, client, repo, cards, host=host, ttl=ttl, clock=clock, say=say, alarm=alarm)


def main(argv: Sequence[str] | None = None) -> int:
    """The detached process (:func:`bounded`), or with ``--pass`` the pass it bounds; 1 when a step of it failed."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forgekeep', description=__doc__)
    parser.add_argument(_INSIDE, action='store_true', dest='one_pass', help='the pass itself, inside the lock and wall')
    args = parser.parse_args(argv)
    root = Path.cwd().resolve()
    if not args.one_pass:
        return bounded(root)
    os.chdir(work_root(root))
    exit_on_sigterm()
    seat = this_seat()
    ttl = timedelta(seconds=POLL_LEASE_TICKS * schedule_tick(section('schedule')))
    try:
        housekeeping(root, unprompted_client, seat=seat, host=card_host(this_machine(), seat), ttl=ttl)
    except (ForgeCallFailed, NoCredential, OSError, ValueError) as failed:
        host_failure(root, failed)
        emit(f'[keep] {type(failed).__name__}: {failed}', err=True)
        return 1
    return 0


# ORIGINAL: 2027-01-02, a turn of 40 minutes advanced its runs for 4
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

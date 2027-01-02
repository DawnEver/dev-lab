"""ADVANCING THE CLUSTER RUNS one tick: each run's next step, results before submits, bounded by the tick's period.

Called by :func:`dev_lab.dev.forgeserve.serve` every tick and by ``forge serve --submit`` for one run.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Final

from lab_commons.hpc.account import ClusterAccount
from lab_commons.hpc.plan import Unplaceable
from lab_commons.hpc.run import NoRoom

from dev_lab.dev import forgerun, forgerunpost, forgerunstate, forgesubmit
from dev_lab.dev.forgealarm import (
    RUN,
    Alarm,
)
from dev_lab.dev.forgeclaim import Claim, forge_now
from dev_lab.dev.forgeserveunread import RETRYABLE
from dev_lab.dev.forgework import Client
from dev_lab.dev.platformparts import run_tag
from dev_lab.dev.tickholder import phase
from dev_lab.supervise.notice import Context


def _why_it_waits(stuck: Exception, slurm: forgerunstate.Cluster) -> str:
    """*stuck* in words; a wait for cores also names the runs holding them, when Slurm answers."""
    if not isinstance(stuck, (NoRoom, Unplaceable)):
        return str(stuck)
    try:
        held = slurm.holders()
    except RuntimeError, OSError, ValueError:
        held = ''  # the wait itself is known; only its holders are not
    return f'{stuck}; the cores are held by: {held}' if held else str(stuck)


#: How long a run whose cluster state can not be parsed is asked again before it is given up, in seconds.
UNREADABLE_S: Final = 6 * 3600.0


def _given_up(
    run: forgerunstate.Run, why: Exception, *, client: Client, say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> bool:  # fmt: skip
    """Release *run* as lost when no tick could parse its cluster state for :data:`UNREADABLE_S`; whether it was.

    A state cut short stays so. Measured 2027-01-02: two states cut by a full disk, every job long ended, kept their
    claims for 31 h, 355 000 files of the account and the heads waiting behind them.
    """
    if not isinstance(why, json.JSONDecodeError) or forgerunstate.untouched_s(run) < UNREADABLE_S:
        return False
    subject = f'the cluster run of {run.sha[:12]} is given up'
    alarm(Alarm(RUN, run.repo_url, subject, f'its state can not be read: {why}', context=Context(sha=run.sha)))
    forgerunpost.release(client, run, f'{RETRYABLE} -- its state on the cluster is cut; claimable again', say)
    forgerunstate.drop(run)
    return True


def advance_runs(
    root: Path,
    runs: Sequence[forgerunstate.Run],
    *,
    client: Callable[[Path], Client],
    machine: str,
    seat: ClusterAccount | None,
    lease: timedelta,
    slurm: forgerunstate.Cluster | None,
    why: str,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
    beat: Callable[[], None] = lambda: None,
    spent: Callable[[], bool] = lambda: False,
    submit: Callable[[forgerunstate.Run], str] | None = None,
) -> list[str]:
    """Advance every run one tick; the shas still in flight. A run that cannot advance waits and alarms.

    Waiting is for a TRANSIENT cause: a run nothing more can come of (its record file gone, its jobs ended without
    one) settles inside :func:`forgerun.advance` -- released, dropped, one alarm -- and is no longer in flight.

    A run's step can be slow (a gather, the routing and the post of a 55k-test record, a submit's prep), so
    the host card is published (*beat*) before each, and once the runs' own period is *spent* (counted from
    the first run, so the rounds before cannot spend it) the runs not yet reached wait for the next tick. A
    tick always advances at least one, and *runs* arrive least recently advanced first
    (:func:`forgerunstate.live`), so the runs one tick leaves are the first the next reaches: every run is
    reached within as many ticks as there are runs. The runs are bounded by one period plus one step, and
    ``forge queue``'s STALE keeps meaning down. A run that CANNOT advance is not marked reached: its file keeps the
    age of its last real step, so retention's ``min_age`` is never fed by a tick re-touching a stuck run (measured
    2026-12-01: every stuck run's file read 0 h old, its jobs long gone).

    RESULTS BEFORE SUBMITS (Ada 2026-11-07): a submit builds and collects on the login node -- over an hour
    cold -- so a finished run never waits behind a collection in its own tick (:func:`forgesubmit.hand_off`).
    """
    if not runs:
        return []
    built = client(root)
    me = Claim(machine, built.whoami(), forge_now(built) + lease, str(seat) if seat else '')
    if slurm is None:  # not on a cluster, or no grant for this account
        for run in runs:
            alarm(
                Alarm(
                    RUN,
                    run.repo_url,
                    f'the cluster run of {run.sha[:12]} cannot advance',
                    why,
                    context=Context(sha=run.sha),
                )
            )
        say(f'[serve] no cluster to advance {len(runs)} run(s) on: {why}')
        return [run.sha for run in runs]
    runs, left = forgesubmit.hand_off(runs, submit, say)
    for at, run in enumerate(runs):
        if at and spent():
            waiting = [one.sha for one in runs[at:]]
            say(f'[serve] the tick ran past its period: {" ".join(sha[:12] for sha in waiting)} wait for the next')
            return left + waiting
        beat()
        phase(f'advancing the cluster run of {run.sha[:12]} ({run.phase})')
        try:
            after = forgerun.advance(
                root, run, client=built, me=me, lease=lease, cluster=slurm, say=say, alarm=alarm,
            )  # fmt: skip
        except (RuntimeError, OSError, ValueError) as stuck:  # Slurm or the build refused: the run waits
            if _given_up(run, stuck, client=built, say=say, alarm=alarm):
                continue
            said = _why_it_waits(stuck, slurm)
            alarm(
                Alarm(
                    RUN,
                    run.repo_url,
                    f'the cluster run of {run.sha[:12]} cannot advance',
                    said,
                    context=Context(sha=run.sha),
                )
            )
            say(f'{run_tag(run.platform, run.sha)}: cannot advance: {said}')
            left.append(run.sha)  # waits UNTOUCHED: its file's age stays the age of its last real step
            continue
        if after is not None:
            forgerunstate.touch(after)
            left.append(after.sha)
    return left

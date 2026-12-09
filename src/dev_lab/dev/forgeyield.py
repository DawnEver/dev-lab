"""INTEGRATION PREEMPTS PR RUNS ON ITS SEAT: a queued integration run is never starved by the seat's own PR heads.

User ruling 2026-12-02 (dev-lab #1305, "P1"). Measured: an integration run's 11 base shards were submitted and
none started in 2.5 h, because the same account kept claiming and advancing PR-head runs whose Slurm jobs filled
the shared allocation; integration outranks a PR only at CLAIM time (:mod:`dev_lab.dev.forgeschedule`).

While a repo's integration run on a seat WAITS -- submitted, no task of it started (:func:`waiting`) -- that seat,
in one tick (:func:`preempt`):

1. claims NO new run of any other ref of that repo (:attr:`Preempted.holds`, a tick's ``yields``);
2. withdraws the NOT-YET-STARTED tasks of its runs of every other ref (the cluster's withdraw, as NEWEST-HEAD-ONLY
   does, :mod:`dev_lab.dev.forgesupersede`); a run with no started task is released :data:`RETRYABLE` at once, one
   with started tasks drains them to their deadline (:func:`dev_lab.dev.forgesupersede.overdue`) and is released
   :data:`RETRYABLE` once none runs -- its claim goes back to the queue, never judged. Each says one line naming
   the integration run it yields to;
3. raises one ``run`` alarm once the integration run has waited past :data:`QUEUED_ALARM_AFTER`, naming it and the
   runs of other refs still holding this seat's jobs -- a wait that was silent before.

Nothing changes for an integration run already running (a task started) or when none waits, and the integration
run itself is never withdrawn. A run already yielding keeps draining whatever integration does next.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Final

from lab_commons.compute.model import Candidate

from dev_lab.dev import forgerunpost
from dev_lab.dev.forgealarm import RUN, Alarm
from dev_lab.dev.forgerunstate import CLAIMED_PHASE, SUBMITTED, Cluster, Run, drop
from dev_lab.dev.forgesupersede import overdue
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import run_tag
from dev_lab.dev.producer import RETRYABLE, Owner, owned
from dev_lab.supervise.notice import Context

__all__ = ['QUEUED_ALARM_AFTER', 'YIELDS_TO', 'Preempted', 'preempt', 'seat_yields', 'waiting']

#: How long an integration run's tasks may stay queued on its seat before the wait alarms. WHY 30 min: once this
#: seat stops claiming and withdraws its PR runs' pending tasks, only their STARTED tasks still hold the
#: allocation, and a base shard is cut to well under that; a wait past it means something else holds the seat.
QUEUED_ALARM_AFTER: Final = timedelta(minutes=30)
#: The phrase every line, progress and release of a yielding run carries: ``yields to the integration run <sha12>``.
YIELDS_TO: Final = 'yields to the integration run'


@dataclass(frozen=True)
class Preempted:
    """One tick's preemption: the runs still to advance, and why this seat claims no candidate (``None``: none held)."""

    runs: tuple[Run, ...]
    holds: Callable[[Candidate], str] | None = None


def waiting(run: Run, cluster: Cluster, integration: str) -> bool:
    """Whether *run* is an integration run whose jobs are on the cluster and none of its tasks has started."""
    submitted = run.ref == integration and run.phase == SUBMITTED and bool(run.job_ids)
    return submitted and not cluster.started_tasks(run).tasks


def preempt(
    runs: Sequence[Run],
    *,
    integration: str,
    trunk: str,
    cluster: Cluster,
    client: Client,
    lease: timedelta,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> Preempted:
    """The module docstring's tick over this seat's *runs* of one repo; the runs left for the advance.

    A yielding run (released, or draining) is never advanced: its withdrawn tasks are no result to gather.
    """
    queued = next((run for run in runs if waiting(run, cluster, integration)), None)
    kept: list[Run] = []
    for run in runs:
        if run.yielded_to:
            _drain(run, cluster=cluster, client=client, lease=lease, say=say)
        elif queued is not None and run.ref not in {integration, trunk} and _unstarted_held(run):
            _yield(run, queued, cluster=cluster, client=client, lease=lease, say=say)
        elif run.ref == integration:
            kept.append(_clocked(run, queued, cluster=cluster, others=runs, alarm=alarm))
        else:
            kept.append(run)
    if queued is None:
        return Preempted(tuple(kept))
    why = f'{YIELDS_TO} {queued.sha[:12]}: its tasks are queued on this seat'

    def holds(one: Candidate) -> str:
        return '' if one.ref in {integration, trunk} else why

    return Preempted(tuple(kept), holds)


def seat_yields(
    root: Path,
    runs: Sequence[Run],
    cluster: Cluster | None,
    *,
    client: Callable[[Path], Client],
    lease: timedelta,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> tuple[list[Run], Callable[[Candidate], str] | None]:
    """:func:`preempt` over *root*'s declared branches on a cluster seat: the runs to advance, and the tick's holds.

    No cluster (a workstation, or no grant) preempts nothing.
    """
    if cluster is None:
        return list(runs), None
    policy = load_policy(root)
    done = preempt(
        runs, integration=policy.integration, trunk=policy.trunk, cluster=cluster, client=client(root), lease=lease,
        say=say, alarm=alarm,
    )  # fmt: skip
    return list(done.runs), done.holds


def _unstarted_held(run: Run) -> bool:
    """Whether *run* holds tasks that may still start here: submitted jobs, or a claim not yet submitted."""
    return bool(run.job_ids) or run.phase == CLAIMED_PHASE


def _reason(sha: str) -> str:
    return owned(Owner.SCHEDULING, f'{RETRYABLE} -- {YIELDS_TO} {sha[:12]} queued on this seat')


def _yield(
    run: Run, queued: Run, *, cluster: Cluster, client: Client, lease: timedelta, say: Callable[[str], None]
) -> Run | None:
    """Withdraw *run*'s unstarted tasks; release it retryable now, or keep it draining its started ones."""
    tag = run_tag(run.platform, run.sha)
    started = cluster.withdraw(run) if run.job_ids else []
    if not started:
        say(f'{tag}: {YIELDS_TO} {queued.sha[:12]} -- pending tasks withdrawn, released retryable')
        forgerunpost.release(client, run, _reason(queued.sha), say)
        drop(run)
        return None
    now = cluster.started_tasks(run).now
    run = forgerunpost.step(run, yielded_to=queued.sha, superseded_at=now)
    say(f'{tag}: {YIELDS_TO} {queued.sha[:12]} -- pending tasks withdrawn, draining jobs {" ".join(started)}')
    return forgerunpost.report(client, run, f'{YIELDS_TO} {queued.sha[:12]}: draining', lease, say)


def _drain(run: Run, *, cluster: Cluster, client: Client, lease: timedelta, say: Callable[[str], None]) -> Run | None:
    """A yielding run's started tasks, drained to their deadline; released retryable once none runs."""
    tag = run_tag(run.platform, run.sha)
    drain = cluster.started_tasks(run)
    cut = cluster.cancel_tasks(run, late) if (late := overdue(drain, since=run.superseded_at)) else []
    if cut:
        say(f'{tag}: {YIELDS_TO} {run.yielded_to[:12]} -- past their deadline, tasks {" ".join(cut)} cancelled')
    if [one for one in drain.tasks if one.job_id not in cut]:
        return forgerunpost.report(client, run, f'{YIELDS_TO} {run.yielded_to[:12]}: draining', lease, say)
    say(f'{tag}: {YIELDS_TO} {run.yielded_to[:12]} -- drained, released retryable')
    forgerunpost.release(client, run, _reason(run.yielded_to), say)
    drop(run)
    return None


def _clocked(
    run: Run, queued: Run | None, *, cluster: Cluster, others: Sequence[Run], alarm: Callable[[Alarm], object]
) -> Run:
    """*run* (an integration run) with when its wait began; one alarm once *queued* waits past the bound."""
    if run is not queued:
        return forgerunpost.step(run, queued_at=0.0) if run.queued_at else run
    now = cluster.started_tasks(run).now
    if not run.queued_at:
        return forgerunpost.step(run, queued_at=now)
    waited = timedelta(seconds=now - run.queued_at)
    if waited > QUEUED_ALARM_AFTER:
        ahead = [f'{one.ref}@{one.sha[:12]}' for one in others if one.ref != run.ref and one.job_ids]
        body = (
            f'its tasks ({" ".join(run.job_ids)}) have been queued {int(waited.total_seconds() // 60)} min, past '
            f'{int(QUEUED_ALARM_AFTER.total_seconds() // 60)} min; runs of other refs ahead of it on this seat: '
            + (' '.join(ahead) if ahead else 'none -- the allocation is held outside this seat')
        )
        subject = f'the integration run of {run.sha[:12]} is starved on its seat'
        alarm(Alarm(RUN, run.repo_url, subject, body, about=f'queued {run.sha[:12]}', context=Context(sha=run.sha)))
    return run


# ORIGINAL: 2026-12-02, dev-lab #1305 P1, a queued integration run preempts its seat's PR runs
__provenance__ = ('original',)

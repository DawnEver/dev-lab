"""THE PREFERRED RUN PREEMPTS THE OTHERS ON ITS SEAT: the user's, then integration's, is not starved by PR heads.

User ruling 2026-12-02 (dev-lab #1305, "P1"). Measured: an integration run's 11 base shards were submitted and
none started in 2.5 h, because the same account kept claiming and advancing PR-head runs whose Slurm jobs filled
the shared allocation; integration outranks a PR only at CLAIM time (:mod:`dev_lab.dev.forgeschedule`).

While a repo's integration run on a seat WAITS -- submitted, no task of it started, or claimed and not submitted for
want of room (:func:`waiting`) -- that seat, in one tick (:func:`preempt`):

1. claims NO new run of any other ref of that repo (:attr:`Preempted.holds`, a tick's ``yields``);
2. withdraws the NOT-YET-STARTED tasks of its runs of every other ref (the cluster's withdraw, as NEWEST-HEAD-ONLY
   does, :mod:`dev_lab.dev.forgesupersede`). A run none of whose tasks ever started is released :data:`REQUEUES` at
   once: its claim goes back to the queue, never judged. One that has WORKED keeps its claim and its answers: its
   started tasks drain to their deadline (:func:`dev_lab.dev.forgesupersede.overdue`), it stays while the hold
   stands, then goes on, and its next gather folds what ran and submits the rest. It is released instead once its
   retry rounds are spent (the rest would settle as lost). Each says one line naming the integration run it yields
   to. A run with NOTHING PENDING has nothing to give back and is left alone: measured 2026-12-22, a run whose four
   tasks had all COMPLETED was released ungathered and ran again;
3. raises one ``run`` alarm once the integration run has waited past :data:`QUEUED_ALARM_AFTER`, naming it and the
   runs of other refs still holding this seat's jobs -- a wait that was silent before.

THE HOLD LASTS ONLY WHILE IT GAINS SOMETHING (refines #1305 P1, never reverses it; user report 2026-12-15: PR heads
held 100+ min behind an integration run whose 7 tasks stayed queued with no PR task of this seat left). P1's intent is
that integration is never starved by the seat's OWN PR heads; once none of them occupies the allocation, the wait is
someone else's (other accounts, the partition, a reservation, a QOS limit) and holding gains nothing. So the hold
(1, 2) stands while a run of another ref OCCUPIES -- a started task, or draining (:func:`occupying`) -- and for
:data:`QUEUED_ALARM_AFTER` after the last one went (:attr:`Run.clear_at`); past that it LIFTS: the seat claims PR
heads again and the alarm says the wait is outside this seat. A PR run that only pends is never withdrawn while
lifted -- the same waiting integration run gains nothing from it. One whose task STARTS ahead of it re-arms the hold:
its pending tasks withdrawn, its started ones drained, and the bound runs again from when none occupies (no flapping:
each hold-lift cycle lasts at least the bound, and in it integration had the allocation first). A yielded claim is
released :data:`~dev_lab.dev.producer.REQUEUES`: open again by itself, on any seat whose hold does not stand.

WHAT THE USER PUT FIRST IS PREFERRED BEFORE INTEGRATION (:data:`USER_LABEL` on a pull request). Its rank was read at
CLAIM time alone: on 2027-01-01 a batch the user had put first was claimed, prepared, and submitted nothing for over
two hours, since the 90 cores its account may hold were promised to 30 queued tasks of a head of lower rank. So a run
of such a ref that waits makes every other ref yield exactly as an integration run does, integration and trunk
excepted: those keep their own jobs.

THE CURRENT MERGE BATCH HAS INTEGRATION'S PRECEDENCE (:mod:`dev_lab.dev.forgebatch`, user ruling 2027-01-02): while it
waits other refs yield as they do for integration, and it never yields itself. What the user put first goes before both.

A SEAT HELD TO NAMED BRANCHES GIVES INTEGRATION NO PRECEDENCE THERE (the allocation record's ``claims``, user ruling
2026-12-23): an integration run outside them neither holds nor withdraws anything. It keeps its own jobs. Measured
2026-12-27: a run of a trunk two landings old made the one branch its account was claimed for yield, twice in a day.

Nothing changes for an integration run already running (a task started) or when none waits, and the integration
run itself is never withdrawn. A run already yielding keeps draining whatever integration does next.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Final

from lab_commons.compute.model import Candidate
from lab_commons.hpc.run import RETRIES

from dev_lab.dev import forgerunpost
from dev_lab.dev.forgealarm import RUN, Alarm
from dev_lab.dev.forgebatch import current
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgerunstate import CLAIMED_PHASE, SUBMITTED, Cluster, Run, drop
from dev_lab.dev.forgesubmit import TO_SUBMIT
from dev_lab.dev.forgesupersede import overdue
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import run_tag
from dev_lab.dev.producer import REQUEUES, Owner, owned
from dev_lab.supervise.notice import Context

__all__ = [
    'QUEUED_ALARM_AFTER', 'USER_LABEL', 'YIELDS_TO', 'Preempted', 'occupying', 'preempt', 'put_first', 'seat_yields',
    'waiting',
]  # fmt: skip

#: How long an integration run's tasks may stay queued on its seat before the wait alarms, and how long after the
#: last task of this seat's other refs left the allocation the hold lasts. WHY 30 min: once this seat stops claiming
#: and withdraws its PR runs' pending tasks, only their STARTED tasks still hold the allocation, and a base shard is
#: cut to well under that; Slurm schedules freed cores within minutes, so a wait past it with none of this seat's
#: tasks ahead means something else holds the allocation.
QUEUED_ALARM_AFTER: Final = timedelta(minutes=30)
#: The phrase every line and progress of a yielding run carries: ``yields to the preferred run <sha12>``; its
#: release says :data:`~dev_lab.dev.producer.REQUEUES` instead.
YIELDS_TO: Final = 'yields to the preferred run'
#: The label by which the user puts a pull request first (:mod:`dev_lab.dev.forgeschedule`, its ``boosts``).
USER_LABEL: Final = 'priority:user'


@dataclass(frozen=True)
class Preempted:
    """One tick's preemption: the runs still to advance, and why this seat claims no candidate (``None``: none held)."""

    runs: tuple[Run, ...]
    holds: Callable[[Candidate], str] | None = None


def put_first(client: Client, say: Callable[[str], None]) -> tuple[tuple[str, ...], str]:
    """The heads of the open pull requests the user put first (:data:`USER_LABEL`), and the current batch.

    A forge that does not answer prefers none of them this tick, said once: integration keeps its precedence.
    """
    try:
        pulls = pr_list(client, state='open')
    except (OSError, ForgeCallFailed) as why:
        say(f'[serve] which heads go first could not be read, none is preferred this tick: {why}')
        return (), ''
    users = tuple(pull.head for pull in pulls if USER_LABEL in pull.labels)
    return users, current((pull.number, pull.head) for pull in pulls)


def waiting(run: Run, cluster: Cluster, preferred: str) -> bool:
    """Whether *run* is a run of *preferred* none of whose tasks has started: its jobs queue, or it has none yet.

    A run still unsubmitted at the tick after its claim found no room. Measured 2026-12-25: a trunk run could not
    submit its first job at two ticks, because one PR run's shards filled the account's cores; only a run with jobs
    in the queue made them yield.
    """
    if run.ref != preferred:
        return False
    if not run.job_ids:
        return run.phase in TO_SUBMIT
    return run.phase == SUBMITTED and not cluster.started_tasks(run).tasks


def _now(run: Run, cluster: Cluster) -> float:
    """The cluster's clock, read with *run*'s jobs; this host's while it has none (a seat is a login node)."""
    return cluster.started_tasks(run).now if run.job_ids else time.time()


def occupying(runs: Sequence[Run], cluster: Cluster, *, spared: Collection[str]) -> list[Run]:
    """The seat's runs of other refs whose tasks hold the allocation now: one whose tasks ended holds nothing."""
    return [
        run for run in runs
        if run.ref not in spared
        and run.job_ids and cluster.started_tasks(run).tasks
    ]  # fmt: skip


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
    outside: Callable[[str], str] = lambda _ref: '',
    first: Sequence[str] = (),
    batch: str = '',
) -> Preempted:
    """The module docstring's tick over this seat's *runs* of one repo; the runs left for the advance.

    *first* are the refs the user put first, preferred before *integration*; *batch* the current merge batch, preferred
    as it is (:func:`put_first`). None of them yields, nor do *integration* and *trunk*.
    *outside* says why a ref is none of those the seat is held to (:func:`~dev_lab.dev.forgeaffinity.outside_claims`).

    A yielding run is never advanced: a gather would submit its withdrawn tasks again, ahead of the preferred one.
    """
    preferred, spared = (*first, integration, batch), {*first, integration, trunk, batch}
    found = next(
        (run for ref in preferred for run in runs if waiting(run, cluster, ref) and not outside(run.ref)), None
    )
    ahead = occupying(runs, cluster, spared=spared) if found else []
    queued = _cleared(found, ahead, cluster) if found else None
    runs = [queued if run is found and queued else run for run in runs]
    holding = queued is not None and (bool(ahead) or not _lifted(queued, cluster))
    kept: list[Run] = []
    for run in runs:
        if run.yielded_to:
            left = _drain(run, holding=holding, cluster=cluster, client=client, lease=lease, say=say)
            kept += [left] if left and not left.yielded_to else []
        elif holding and queued and run.ref not in spared and _gives_back(run, cluster):
            _yield(run, queued, cluster=cluster, client=client, lease=lease, say=say)
        elif run.ref in preferred:
            kept.append(_clocked(run, queued, cluster=cluster, ahead=ahead, alarm=alarm))
        else:
            kept.append(run)
    if queued is None or not holding:
        return Preempted(tuple(kept))
    why = f'{YIELDS_TO} {queued.sha[:12]}: its tasks are queued on this seat'

    def holds(one: Candidate) -> str:
        return '' if one.ref in spared else why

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
    outside: Callable[[str], str] = lambda _ref: '',
) -> tuple[list[Run], Callable[[Candidate], str] | None]:
    """:func:`preempt` over *root*'s declared branches on a cluster seat: the runs to advance, and the tick's holds.

    No cluster (a workstation, or no grant) preempts nothing. Nor does a tick in which one run's cluster state cannot be
    read: that is one run's fault, told by an alarm, and every run is advanced as if none yielded -- it stopped a whole
    seat for an hour (2026-12-24, a live state refused as a retired shape).
    """
    if cluster is None:
        return list(runs), None
    policy = load_policy(root)
    try:
        users, batch = put_first(client(root), say) if len(runs) > 1 else ((), '')
        done = preempt(
            runs, integration=policy.integration, trunk=policy.trunk, cluster=cluster, client=client(root), lease=lease,
            say=say, alarm=alarm, outside=outside, first=users, batch=batch,
        )  # fmt: skip
    except (RuntimeError, ValueError) as why:  # lab-commons' RetiredState is a ValueError, a missing state the other
        repo = runs[0].repo_url
        alarm(Alarm(RUN, repo, 'no run yields this tick: a cluster state cannot be read', str(why), about='yield'))
        return list(runs), None
    return list(done.runs), done.holds


def _gives_back(run: Run, cluster: Cluster) -> bool:
    """Whether *run* holds tasks that may still start here: some pending, or a claim or a build with no round yet."""
    if not run.job_ids:
        return run.phase == CLAIMED_PHASE
    look = cluster.started_tasks(run)
    return bool(look.pending) or not (look.tasks or look.ended)


def _cleared(run: Run, ahead: Sequence[Run], cluster: Cluster) -> Run:
    """Waiting *run* with :attr:`Run.clear_at` kept: reset while a run of *ahead* occupies, else since when none did."""
    clear_at = 0.0 if ahead else run.clear_at or _now(run, cluster)
    return run if clear_at == run.clear_at else forgerunpost.step(run, clear_at=clear_at)


def _lifted(run: Run, cluster: Cluster) -> bool:
    """Whether waiting *run*'s hold has lifted: none of this seat's tasks ahead of it for past the bound."""
    clear = bool(run.clear_at)
    return clear and timedelta(seconds=_now(run, cluster) - run.clear_at) > QUEUED_ALARM_AFTER


def _reason(sha: str) -> str:
    minutes = int(QUEUED_ALARM_AFTER.total_seconds() // 60)
    return owned(
        Owner.SCHEDULING,
        f'{REQUEUES} the preferred {sha[:12]} starts or {minutes} min pass with no task of this seat ahead',
    )


def _yield(
    run: Run, queued: Run, *, cluster: Cluster, client: Client, lease: timedelta, say: Callable[[str], None]
) -> Run | None:
    """Withdraw *run*'s unstarted tasks; release it now when none ever started, else keep it and its answers."""
    tag = run_tag(run.platform, run.sha)
    ended = bool(run.job_ids) and cluster.started_tasks(run).ended
    started = cluster.withdraw(run) if run.job_ids else []
    if not started and not ended:
        say(f'{tag}: {YIELDS_TO} {queued.sha[:12]} -- pending tasks withdrawn, released retryable')
        forgerunpost.release(client, run, _reason(queued.sha), say)
        drop(run)
        return None
    now = cluster.started_tasks(run).now
    run = forgerunpost.step(run, yielded_to=queued.sha, superseded_at=now)
    say(f'{tag}: {YIELDS_TO} {queued.sha[:12]} -- pending tasks withdrawn, draining jobs {" ".join(started) or "none"}')
    return forgerunpost.report(client, run, f'{YIELDS_TO} {queued.sha[:12]}: draining', lease, say)


def _drain(
    run: Run, *, holding: bool, cluster: Cluster, client: Client, lease: timedelta, say: Callable[[str], None]
) -> Run | None:
    """A yielding run's started tasks drained to their deadline; then kept while *holding*, and going on after it.

    Its withdrawn tasks spend one round of :data:`~lab_commons.hpc.run.RETRIES`: with none left it is released.
    """
    tag = run_tag(run.platform, run.sha)
    drain = cluster.started_tasks(run)
    cut = cluster.cancel_tasks(run, late) if (late := overdue(drain, since=run.superseded_at)) else []
    if cut:
        say(f'{tag}: {YIELDS_TO} {run.yielded_to[:12]} -- past their deadline, tasks {" ".join(cut)} cancelled')
    if [one for one in drain.tasks if one.job_id not in cut]:
        return forgerunpost.report(client, run, f'{YIELDS_TO} {run.yielded_to[:12]}: draining', lease, say)
    if 0 < len(cluster.rounds(run)) <= RETRIES:
        if holding:
            return forgerunpost.report(client, run, f'{YIELDS_TO} {run.yielded_to[:12]}: answers kept', lease, say)
        say(f'{tag}: yielded to the preferred run {run.yielded_to[:12]} -- goes on with what is left')
        return forgerunpost.step(run, yielded_to='', superseded_at=0.0)
    say(f'{tag}: {YIELDS_TO} {run.yielded_to[:12]} -- drained, released retryable')
    forgerunpost.release(client, run, _reason(run.yielded_to), say)
    drop(run)
    return None


def _clocked(
    run: Run, queued: Run | None, *, cluster: Cluster, ahead: Sequence[Run], alarm: Callable[[Alarm], object]
) -> Run:
    """*run* (of a preferred ref) with when its wait began; one alarm once *queued* waits past the bound."""
    if run is not queued:
        return forgerunpost.step(run, queued_at=0.0, clear_at=0.0) if run.queued_at or run.clear_at else run
    now = _now(run, cluster)
    if not run.queued_at:
        return forgerunpost.step(run, queued_at=now)
    waited = timedelta(seconds=now - run.queued_at)
    if waited > QUEUED_ALARM_AFTER:
        named = ' '.join(f'{one.ref}@{one.sha[:12]}' for one in ahead)
        clear = int((now - run.clear_at) // 60) if run.clear_at else 0
        outside = (
            f'none for {clear} min -- it waits on something outside this seat (other accounts, the partition, a '
            'reservation or a QOS limit; the seat reads no Slurm pending reason), so '
            + ('this seat claims PR heads again' if _lifted(run, cluster) else 'the hold lifts past the bound')
        )
        jobs = ' '.join(run.job_ids) or 'none submitted yet, for want of room'
        body = (
            f'its tasks ({jobs}) have been queued {int(waited.total_seconds() // 60)} min, past '
            f'{int(QUEUED_ALARM_AFTER.total_seconds() // 60)} min; runs of other refs ahead of it on this seat: '
            + (named or outside)
        )
        subject = f'the preferred run of {run.sha[:12]} is starved on its seat'
        alarm(Alarm(RUN, run.repo_url, subject, body, about=f'queued {run.sha[:12]}', context=Context(sha=run.sha)))
    return run


# ORIGINAL: 2026-12-02, dev-lab #1305 P1, a queued integration run preempts its seat's PR runs
# REFINED: 2026-12-15, the hold lasts only while this seat's own PR tasks occupy, plus the bound
# REFINED: 2027-01-01, what the user put first is preferred before integration (B464)
# REFINED: 2027-01-02, the current merge batch is preferred as integration is (toolchain D320)
__provenance__ = ('original',)

"""A LONG PRODUCER IS A RESUMABLE TICK -- the cluster part, advanced one step per ``forge serve`` call.

WHY A TICK AND NOT A PROCESS. A cluster run takes hours; a login node's cron tick, a reaper or a
reboot does not let one process live that long. A blocking producer orphaned its Slurm jobs, its claim
aged out, and another account re-claimed the commit into a duplicate run (design 2026-10-11, gap 1).
So each ``forge serve`` invocation ADVANCES ON-DISK STATE and returns:

    claimed -> submitting -> submitted (Slurm job ids) -> gathered (the run record) -> published -> released

DECLARED OUTPUTS SHIP WITH THE RECORD. The outputs a part declares (``[tool.lab_commons.hpc] outputs``,
captured in the run when it is claimed -- declared at REQUEST time) are packed from the run's work
tree and put in the artifact store (:mod:`dev_lab.dev.artifacts`) after the record is gathered and
before it is posted; the record's ``artifacts`` manifest names them. A declared output that is missing
releases the part as an error and alarms. Each serve tick on a cluster also cleans the stores
(:func:`dev_lab.dev.forgeship.tidy`) of this host's own account's runs: one of several writers.

One file per run, keyed by repo + sha + platform + scope, under ``forge-runs/`` beside the machine
file (:func:`directory`) -- in the account's home, so any login host of that account sees it.

SLURM IS THE TRUTH FOR JOB STATE; THE FILE ONLY SAYS HOW FAR THIS SIDE GOT. ``submitted`` is decided
by the run state ``hpc`` keeps on the cluster (``<root>/runs/<sha>/<part>/state.json``), and gathering asks
``sacct`` (:func:`lab_commons.hpc.gather.gather_run`). A crash between ticks therefore resumes; it never
resubmits: a ``claimed`` run whose jobs exist (by ``squeue`` job name) but whose run state was never
written is an ORPHAN -- it raises an alarm and waits for a human to ``scancel`` it, because submitting
again would double the run.

A RUN NOTHING MORE WILL COME OF SETTLES, ONCE (:func:`_settle`). A ``submitted`` run whose part has no
state and no job of its name never ran; one whose jobs ended without a record never will have one. Each
is released with its reason on record and its file dropped -- one alarm, never one per tick (Ada,
2026-10-17: two femm runs re-alarmed "ended without a record" every tick). A run that never ran is
released RETRYABLE while its sha is its ref's tip, else settled as superseded. So is a gathered run whose
OWN TREE refuses to publish (a retired ``[tool.lab_commons]`` table at its sha): no retry changes the sha,
so it is released inconclusive naming the cause (Ada, 2026-10-30: adb3e21b88e2 held ``publishing`` every
tick). So is a gathered run whose OWN RECORD FILE is gone (log retention or a quota cleanup removed it): nothing
can publish it, so it is released RETRYABLE while its sha is its ref's tip -- the part is tested anew -- naming the
file (a verification account, 2026-11-14..12-17: two such runs held ``publishing`` and alarmed every tick). A
transient failure (the forge, the network, an outdated kit on this host, any other missing file) still waits and
retries.

INTENT BEFORE ACTION (design D19). The run file says ``submitting`` -- fsynced -- BEFORE ``sbatch`` is
called, so a crash between the submit and the run state ``hpc`` writes after it is never an orphan: jobs of
the run's name found under a ``submitting`` run are THIS run's interrupted submit, by the journal's word.
They are cancelled (no state on the cluster says how to gather them) and the run is submitted afresh, with
no human in the loop. Jobs found under a ``claimed`` run were never journaled as ours and still alarm.

ONLY THE OWNER RENEWS. Every tick re-claims the run's commit through the forge's race
(:func:`dev_lab.dev.forgeclaim.claim`) before advancing it. A claim another owner now holds stands
this run DOWN (its file is dropped, nothing is produced, an alarm says so); a live claim held by
ANOTHER LOGIN HOST OF THIS ACCOUNT is left alone entirely -- ONE HOST PER ACCOUNT, and this is its
guard, since ``flock`` on GPFS does not lock across hosts.

PROGRESS TRAVELS ON THE CLAIM. Whenever where the run stands changes -- ``building``, ``queued 0/93``,
``running 40/93 done 12/93``, ``publishing`` -- the owner re-posts its pending claim with that progress
(:class:`dev_lab.dev.forgeclaim.Claim`), so any machine with a forge credential sees it; the final
status links the run record.

NEWEST-HEAD-ONLY: A COALESCED REF'S RUN LOSES ITS PENDING TASKS THE TICK ITS REF MOVES ON, AND ITS STARTED ONES
DRAIN TO A DEADLINE (user rulings 2026-10-22, 2026-10-24 "B"). A run of a ``Schedule.coalesce`` class whose sha is
no longer its ref's tip has every NOT-YET-STARTED task withdrawn (:func:`lab_commons.hpc.run.withdraw_pending`); a
STARTED task drains -- the run keeps its claim as ``draining`` -- until its DEADLINE: its learned limit (the
packer's estimate times ``policy.safety``, the figure its ``--time`` was cut from) counted from supersession or
its own start, whichever is later (:func:`dev_lab.dev.forgesupersede.overdue`). Past it, that task alone is cancelled
and its tests are left
for the tip. Once none runs the run is released as superseded naming the tip and dropped -- one alarm. The tip
waits behind it (:mod:`forgecoalesce`), so its run carries every outcome the drained tasks finished
(:mod:`dev_lab.dev.forgecarry`). Ada 2026-10-24: five superseded heads of live PRs held one account up to 1 d 16 h.
DRAINING BUYS THE TIP ITS FINISHED SHARDS and nothing else: a drained task that has STOPPED finishing tests buys
nothing, so the serve's stall watch cancels it like any other (:meth:`dev_lab.dev.forgeslurm.SlurmCluster.stalled`)
-- Ada 2026-10-24..26, eight drained tasks each spun 34-41 h on one hung test, their deadline cut from an
estimate a doubled kill floor had inflated past every partition's wall.
A run whose REF IS GONE (merged or closed) has no tip to drain for: unless the integration tip carries its
result (equivalent, P6), every job is cancelled, started ones too (:func:`dev_lab.dev.forgesupersede.superseding_tip`).
Ada 2026-10-22: 44% of a week's forge core-h was
cancelled while running, 34 points of it for supersession. A DOCS-ONLY tip
never supersedes it: its part is this run's result, carried on landing (DOCS-ONLY-CARRIES). Asked before a
submit and at every gather. Ada 2026-10-19: integrate/main's tip waited hours behind an older sha's array;
2026-10-21: a superseded pr head kept 70 array tasks running on carol, eating the grant's QOS room.

A STARTED INTEGRATION RUN FINISHES (D111, integrator 2026-10-31). The forge merges into integration many times an
hour and a base takes hours, so superseding it left no integration commit a full verdict -- 6a335d1e9f released at
50/51 jobs -- and ``integrate promote`` nothing to promote. Once a job of it is submitted, an integration run is
never superseded: it publishes on its own sha, and the newest tip waits behind it (:mod:`forgecoalesce`). A run not
yet submitted is still dropped for the newer tip. A PR head keeps NEWEST-HEAD-ONLY: only its head's verdict gates
its merge, and its tip carries what its drained tasks finished.
A ref of any OTHER class is tested at every pushed sha: its run finishes and posts on its own sha, and when
the tip is reach-equivalent its record is posted on the tip too, as a part naming the sha it was judged at.

A SUBMIT REFUSED ON THE QOS LIMIT IS NO ROOM (:data:`lab_commons.hpc.cluster.SUBMIT_LIMIT`): released RETRYABLE,
so a grant with headroom claims the part, never a run alarming "cannot advance" every tick holding its claim.

THE RUN STATE -- the file, its schema and the cluster protocol -- lives in :mod:`dev_lab.dev.forgerunstate`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Final

from lab_commons.hpc.cluster import Unreachable
from lab_commons.hpc.declared import RetiredTable
from lab_commons.hpc.records import read_record, write_record
from lab_commons.hpc.shell import FULL
from lab_commons.hpc.tree import NotSubmitted

from dev_lab.dev import forgerunpost, forgerunshow, forgeship
from dev_lab.dev.artifacts import MissingOutput, OutputBudgetRefused, run_id
from dev_lab.dev.artifactstores import RECORD_ARCHIVES, RECORD_INDEXES, OutputIntegrityRefused, manifest_of
from dev_lab.dev.fetchedrefs import tip_of
from dev_lab.dev.forgealarm import LEASE, RUN, Alarm
from dev_lab.dev.forgecarry import publish
from dev_lab.dev.forgeclaim import DONE, MINE, Claim, Work, assess, claim, forge_now
from dev_lab.dev.forgecoalesce import PUBLISHING
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeoom import budget_alarm, budget_spent
from dev_lab.dev.forgerequest import CONTEXT_PREFIX
from dev_lab.dev.forgeroute import pyproject_at, route
from dev_lab.dev.forgerunstate import (
    CLAIMED_PHASE,
    GATHERED,
    PUBLISHED,
    SUBMITTED,
    SUBMITTING,
    Cluster,
    Run,
    Unrecorded,
    drop,
    save,
)
from dev_lab.dev.forgestatus import DESCRIPTION_LIMIT, CommitStatus, status_history
from dev_lab.dev.forgesupersede import (
    REF_GONE,
    SUPERSEDED_BY,
    drain_settled,
    supersede,
    superseded_reason,
    superseding_tip,
)
from dev_lab.dev.forgewithdraw import withdrawn
from dev_lab.dev.forgework import Client
from dev_lab.dev.increment import increment
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import PartRefusal, run_tag
from dev_lab.dev.producer import RETRYABLE, ProducerExit, release_reason
from dev_lab.dev.requeue import newest_head
from dev_lab.supervise.notice import Context

__all__ = ['advance', 'start']

#: What a tick may do with a run (:func:`_hold`).
_ADVANCE: Final = 'advance'
_WAIT: Final = 'wait'
_GONE: Final = 'gone'
_SETTLED_SUPERSEDED: Final = 'settled superseded'  # settled on the forge for a newer head: drained, never posted
_WITHDRAWN: Final = 'withdrawn'  # released by forge run withdraw: drained, never posted
#: What releases a run no tick can take further (:func:`_release`): it ran no judged test, or its own tree refuses.
_RELEASED: Final = (MissingOutput, OutputBudgetRefused, OutputIntegrityRefused, NotSubmitted, PartRefusal, RetiredTable)


def start(work: Work, owner: Claim) -> Run:
    """The run of a part just claimed: phase ``claimed``, saved before anything is submitted."""
    if work.cluster is None:
        msg = f'{work.sha[:12]}: a cluster run needs a claimed cluster part'
        raise ValueError(msg)
    part = work.cluster
    run = Run(
        repo_url=part.repo_url, sha=work.sha, ref=work.ref, collect=part.collect, output=str(part.output),
        owner=owner.description(), platform=work.platform, outputs=part.outputs, scope=work.scope,
        request=work.request if work.request.startswith(CONTEXT_PREFIX) else '',
        cpu=float(work.demand.get('cpu', 0.0)),
    )  # fmt: skip
    save(run)
    return run


def advance(
    root: Path,
    run: Run,
    *,
    client: Client,
    me: Claim,
    lease: timedelta,
    cluster: Cluster,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], None],
) -> Run | None:
    """Take *run* as far as it goes without waiting; the run as left, or ``None`` once released or stood down."""
    tag = run_tag(run.platform, run.sha)
    held, run = _hold(run, root=root, client=client, me=me, lease=lease, say=say, alarm=alarm, tag=tag)
    if held != _ADVANCE:
        return _not_advanced(held, run, cluster=cluster, say=say, tag=tag)
    try:  # a build that submitted nothing, like an inconclusive record, ran no test: released, never red
        if run.phase in {CLAIMED_PHASE, SUBMITTING}:
            if tip := superseding_tip(root, run, client, say):  # its ref moved on: no submit, the tip takes the slot
                return supersede(client, run, tip, cluster=cluster, lease=lease, say=say, alarm=alarm, tag=tag)
            run = _based(root, client, run, say=say, tag=tag)
            submitted = _submit(run, client=client, lease=lease, cluster=cluster, say=say, alarm=alarm, tag=tag)
            if submitted is None:
                return run
            run = submitted
        if run.phase == SUBMITTED:
            gathered = _gather(root, run, client=client, lease=lease, cluster=cluster, say=say, alarm=alarm, tag=tag)
            if gathered is None or gathered.phase == SUBMITTED:  # settled, or still running
                return gathered
            run = gathered
        if run.phase == GATHERED:
            run = _published(root, run, client=client, cluster=cluster, say=say, tag=tag)
    except (*_RELEASED, FileNotFoundError) as why:  # any missing file but its OWN record is transient: it waits
        _release(root, run, why, client=client, say=say, alarm=alarm)
        return None
    drop(run)
    say(f'{tag}: published and released')
    return None


def _release(
    root: Path, run: Run, why: Exception, *, client: Client, say: Callable[[str], None], alarm: Callable[[Alarm], None]
) -> None:
    """Release *run* that no tick can take further, and drop it; *why* a missing file other than its record, raised.

    A run whose OWN record file is gone (retention or a quota cleanup) settles RETRYABLE: the part is tested anew.
    """
    if isinstance(why, FileNotFoundError):
        if not run.record or why.filename is None or Path(why.filename) != Path(run.record):
            raise why
        gone = f'its record {run.record} is gone'
        _settle(root, run, client=client, why=gone, say=say, alarm=alarm, ran=False, lost='its record is gone')
        return
    say(f'{run_tag(run.platform, run.sha)}: {why}')
    forgerunpost.release(client, run, forgerunpost.release_reason_for(run, why, alarm), say)
    drop(run)


def _published(root: Path, run: Run, *, client: Client, cluster: Cluster, say: Callable[[str], None], tag: str) -> Run:
    """A gathered run posted: a part's record routed, shipped and published; a seat's request settled on its context."""
    if run.request:  # a request (dev_lab.dev.forgeseatrequest) is no part: its own context, no route, no part posted
        forgerunpost.settle_request(client, run, say)
        return forgerunpost.step(run, phase=PUBLISHED)
    # routed BEFORE the part is posted: an INCONCLUSIVE record is refused a part, yet each red it
    # reported is real (dev_lab.dev.forgeroute); re-routing an unchanged record writes nothing.
    for one in route(client, read_record(Path(run.record)), pyproject_at(root, run.sha)):
        say(f'{tag}: routed {one.area} {one.action}' + (f' #{one.number}' if one.number else ''))
    run = _ship(root, run, client=client, cluster=cluster, say=say, tag=tag)
    say(publish(root, Path(run.record), client=client, ref=run.ref, sha=run.sha, platform=run.platform, base=run.base))
    return forgerunpost.step(run, phase=PUBLISHED)


def _gather(
    root: Path,
    run: Run,
    *,
    client: Client,
    lease: timedelta,
    cluster: Cluster,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], None],
    tag: str,
) -> Run | None:
    """A submitted run gathered (phase ``gathered``), still running (``submitted``), or ``None`` once settled."""
    ids = tuple(cluster.submitted(run))
    if not ids and not cluster.orphans(run):  # no state and no job of this part: it never ran
        _settle(root, run, client=client, why='no job of this part was ever submitted', say=say, alarm=alarm, ran=False)
        return None
    if tip := superseding_tip(
        root, run, client, say
    ):  # its pending tasks go, its started ones drain (ruling 2026-10-22)
        return supersede(client, run, tip, cluster=cluster, lease=lease, say=say, alarm=alarm, tag=tag)
    try:
        record = cluster.gather(run)
    except Unrecorded as why:
        forgerunpost.killed(client, run, cluster.killed(run), say, tag)
        _settle(root, run, client=client, why=str(why), say=say, alarm=alarm, ran=True)
        return None
    except NotSubmitted, Unreachable:  # released by advance / transient: never read as a lost run
        raise
    except RuntimeError as why:
        # Its cluster state cannot be read (2026-11-08: the tree's manifest.json gone). With no job of it in
        # Slurm nothing more comes of it: released RETRYABLE, never held every tick with the account's memory.
        if cluster.orphans(run):
            raise
        _settle(root, run, client=client, why=f'its cluster state is gone: {why}', say=say, alarm=alarm, ran=False)
        return None
    if record is None:
        # hpc submits retry rounds inside a gather: re-read every round's job id each tick (Ada,
        # 2026-10-12: the submit's r0 id was still shown while r2 ran).
        run = forgerunpost.step(run, job_ids=tuple(cluster.submitted(run)) or ids or run.job_ids)
        say(f'{tag}: running (job {run.job_ids[-1]}, round {len(run.job_ids)})')
        run, lost, rounds = forgerunshow.publish_rounds(client, run, cluster, say, tag)
        progress = cluster.progress(run)
        said = f'{progress}; {forgerunshow.rerun_words(lost, rounds)}' if lost else progress  # the queue names the door
        return forgerunpost.report(client, run, said, lease, say)
    forgerunpost.killed(client, run, cluster.killed(run, record), say, tag)
    if spent := budget_alarm(run.repo_url, run.sha, budget_spent(record)):
        alarm(spent)
    run = forgerunpost.step(run, phase=GATHERED, record=str(record))
    return forgerunpost.report(client, run, PUBLISHING, lease, say)


def _settle(
    root: Path,
    run: Run,
    *,
    client: Client,
    why: str,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], None],
    ran: bool,
    lost: str = 'never submitted',
) -> None:
    """Release a run nothing more will come of, with the reason on record, and drop it: ONE alarm, never one per tick.

    A run that RAN and wrote no record is inconclusive (a human reads its lines). One that left no result --
    *lost* says how: never submitted, or its record gone -- is released RETRYABLE while its sha is still its
    ref's tip (the candidate any host claims again), else settled as superseded -- the newer tip is the candidate.
    """
    if ran:
        reason = release_reason(ProducerExit.INCONCLUSIVE, outage=None, detail=': ended without a record')
    elif newest_head(run.sha, tip := tip_of(root, run.ref)):
        reason = f'{RETRYABLE} -- {lost}; claimable again'
    else:
        reason = superseded_reason(tip or REF_GONE, f'{lost}, and {run.ref} moved on')
    reason = reason[:DESCRIPTION_LIMIT]
    alarm(
        Alarm(
            RUN,
            run.repo_url,
            f'the cluster run of {run.sha[:12]} settled',
            f'{why}; {reason}',
            context=Context(sha=run.sha),
        )
    )
    say(f'{run_tag(run.platform, run.sha)}: {why} -- {reason}')
    forgerunpost.release(client, run, reason, say)
    drop(run)


def _based(root: Path, client: Client, run: Run, *, say: Callable[[str], None], tag: str) -> Run:
    """*run* naming its base when it is an integration part with a PASS ancestor (:func:`increment`, D141).

    Decided once, before the first submit; a request (``forge request full``) and a PR head never take one.
    """
    if run.base or run.request or run.scope != FULL:
        return run
    try:
        integration = load_policy(root).integration
    except ValueError, OSError, subprocess.SubprocessError:  # an unreadable declaration: the full suite runs
        return run
    if run.ref != integration:
        return run
    found = increment(root, client, run.sha)
    if found is None:
        say(f'{tag}: no PASS ancestor or a delta reaching every test -- the full suite runs')
        return run
    say(f'{tag}: incremental on base {found.base[:12]} -- {len(found.tests)} test file(s) the delta reaches')
    return forgerunpost.step(run, base=found.base)


def _submit(
    run: Run,
    *,
    client: Client,
    lease: timedelta,
    cluster: Cluster,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], None],
    tag: str,
) -> Run | None:
    """*run* submitted: jobs :func:`forgerunpost.adoptable` gives adopted, else journaled then sbatch; ``None``: held.

    Jobs of the run's name under a ``claimed`` run alarm and wait (never journaled as ours); under a
    ``submitting`` run they are this run's interrupted submit: cancelled, and the run submitted afresh.
    """
    ids = forgerunpost.adoptable(client, run, cluster)
    if not ids:
        orphans = cluster.orphans(run)
        if orphans and run.phase == CLAIMED_PHASE:
            alarm(forgerunpost.orphaned(run, orphans))
            say(f'{tag}: orphaned jobs {" ".join(orphans)} -- not resubmitted')
            return None
        if orphans:
            cancelled = cluster.cancel(dataclasses.replace(run, job_ids=tuple(orphans)))
            say(f'{tag}: an interrupted submit left jobs {" ".join(cancelled)} -- cancelled, resubmitting')
        run = forgerunpost.report(client, forgerunpost.step(run, phase=SUBMITTING), 'building', lease, say)
        ids = cluster.submit(run)
        say(f'{tag}: submitted jobs {" ".join(ids)}')
    return forgerunpost.step(run, phase=SUBMITTED, job_ids=tuple(ids))


def _ship(root: Path, run: Run, *, client: Client, cluster: Cluster, say: Callable[[str], None], tag: str) -> Run:
    """Store the declared outputs and name them, with their member index, in the record; idempotent per run."""
    record = read_record(Path(run.record))
    if not run.outputs or RECORD_ARCHIVES in record:
        return run
    if not run.artifact:
        account = run.claim.hpc.rpartition('/')[2]  # the claim owner's cluster account names the writer
        run = forgerunpost.step(run, artifact=run_id(run.sha, run.platform, account, forge_now(client)))
    stored = forgeship.store_outputs(
        root, client, cluster.tree(run), run.outputs, ident=run.artifact, workdir=Path(run.output)
    )
    ref = stored.ref
    shipped = {**record, RECORD_ARCHIVES: [manifest_of(ref)], RECORD_INDEXES: stored.index()}
    run = forgerunpost.step(run, record=str(write_record(shipped, Path(run.record).parent)))
    say(f'{tag}: {len(run.outputs)} declared output(s) stored as {ref.backend}:{ref.ref} ({ref.bytes} bytes)')
    return run


def _hold(
    run: Run,
    *,
    root: Path,
    client: Client,
    me: Claim,
    lease: timedelta,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], None],
    tag: str,
) -> tuple[str, Run]:
    """Whether this host advances *run* (renewed), waits (leaves it), or it is gone (released or stood down).

    A live claim of its own is renewed only once a third of the lease has passed, so a five-minute cron
    does not post a status every five minutes. A release on it is requeued only while its sha is still its ref's
    newest head (:func:`~dev_lab.dev.requeue.newest_head`); a superseded run stays settled.
    """
    now = forge_now(client)
    owner = run.claim
    history = status_history(client, run.sha)
    newest = newest_head(run.sha, tip_of(root, run.ref))
    state, holder = assess(history, run.context, me=owner, now=now, newest=newest)
    if (pulled := withdrawn(history, run.context, owner)) or state == DONE:  # forge run withdraw
        return (_WITHDRAWN if pulled else _done(run, history, say=say, tag=tag)), run
    foreign_host = not owner.same_owner(me) and owner.hpc == me.hpc
    if foreign_host and state == MINE:  # another login host of this account holds it live: one host per account
        say(f'{tag}: owned live by {owner.machine} under {owner.hpc} -- this host does nothing')
        return _WAIT, run
    if state == MINE and owner.same_owner(me) and holder is not None and holder.until - now > lease * 2 / 3:
        return _ADVANCE, run
    renewal = dataclasses.replace(me, until=now + lease, progress=run.progress)  # a renewal keeps showing progress
    try:
        held = claim(client, Work(run.ref, run.sha, run.platform, state, request=run.context), renewal)
    except ForgeCallFailed as failed:
        alarm(
            Alarm(
                LEASE,
                run.repo_url,
                f'cannot renew the claim on {run.sha[:12]}',
                str(failed),
                context=Context(sha=run.sha),
            )
        )
        say(f'{tag}: could not renew its claim: {failed}')
        return _WAIT, run
    if held.state != MINE:
        holder = held.holder or renewal
        alarm(forgerunpost.lost(run, holder))
        say(f'{tag}: lost the race to {holder.login}@{holder.machine} -- standing down')
        drop(run)
        return _GONE, run
    if not owner.same_owner(me):
        say(f'{tag}: adopted from {owner.machine} (its lease lapsed); Slurm says where the run is')
        run = dataclasses.replace(run, owner=renewal.description())
        save(run)
    return _ADVANCE, run


def _settled_superseded(history: Sequence[CommitStatus], context: str) -> bool:
    """Whether *context*'s latest post on the commit settled it :data:`SUPERSEDED_BY` a newer head."""
    posts = [one for one in history if one.context == context]
    return bool(posts) and posts[-1].state == 'error' and posts[-1].description.startswith(SUPERSEDED_BY)


def _done(run: Run, history: Sequence[CommitStatus], *, say: Callable[[str], None], tag: str) -> str:
    """What becomes of *run* whose part is settled on the forge: drained when settled superseded, else dropped."""
    if _settled_superseded(history, run.context):
        return _SETTLED_SUPERSEDED
    say(f'{tag}: the part is already settled on the forge -- released')
    drop(run)
    return _GONE


def _not_advanced(held: str, run: Run, *, cluster: Cluster, say: Callable[[str], None], tag: str) -> Run | None:
    """The run as a tick that does not advance it leaves it: waiting, gone, or drained after a forge settlement."""
    if held == _SETTLED_SUPERSEDED:  # forge run supersede settled it: the Slurm half, nothing posted
        return drain_settled(run, cluster=cluster, say=say, tag=tag, settled='settled superseded on the forge')
    if held == _WITHDRAWN:  # forge run withdraw released it retryable: the same Slurm half, nothing posted
        return drain_settled(run, cluster=cluster, say=say, tag=tag, settled='withdrawn on the forge')
    return run if held == _WAIT else None


__provenance__ = ('original',)

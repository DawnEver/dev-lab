"""A cluster run's forge-facing posts and saved steps, for :mod:`dev_lab.dev.forgerun`.

Progress re-posted on the owner's claim, a release with its reason, a phase step saved to the run's state
file, and the alarms a run raises when it loses its claim or finds jobs it never recorded.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.hpc.declared import RetiredTable
from lab_commons.hpc.records import read_record
from lab_commons.hpc.run import NoRoom
from lab_commons.outcomes import Conclusion

from dev_lab.dev.artifacts import MissingOutput, OutputBudgetRefused
from dev_lab.dev.artifactstores import OutputIntegrityRefused
from dev_lab.dev.forgealarm import LEASE, RUN, Alarm
from dev_lab.dev.forgeclaim import Claim, forge_now
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerequesthost import verdict
from dev_lab.dev.forgerunstate import Cluster, Killed, Run, save
from dev_lab.dev.forgestatus import DESCRIPTION_LIMIT, status_history, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.lookslurm import build_log_door
from dev_lab.dev.partenvironment import CAUSE, DOOR
from dev_lab.dev.platformparts import PartRefusal, part_of, run_tag
from dev_lab.dev.producer import RETRYABLE, Owner, ProducerExit, owned, release_reason
from dev_lab.supervise.notice import Context

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import timedelta

__all__ = [
    'adoptable',
    'collection_died',
    'killed',
    'lost',
    'orphaned',
    'release',
    'release_reason_for',
    'report',
    'settle_request',
    'step',
]

#: The cluster collector's line for a run that failed AS A WHOLE (``lab_commons.hpc.collect``): pytest's exit and its
#: last line, quoted by the refusal that nothing was collected.
_DIED: Final = re.compile(r'collection run failed -- pytest exit \d+: (?:E\s+)?(?P<cause>.+)')
#: pytest's spelling of a missing module, shortened to the module so the status keeps it whole.
_NO_MODULE: Final = re.compile(r"No module named '(?P<module>[^']+)'")


def collection_died(said: str) -> str:
    """The cause a collection that died as a whole names in *said* (``ModuleNotFoundError: <module>``); ``''``."""
    found = _DIED.search(said)
    return _NO_MODULE.sub(r'\g<module>', found['cause'].strip()) if found else ''


def adoptable(client: Client, run: Run, cluster: Cluster) -> list[str]:
    """The jobs the cluster recorded for *run*'s sha that a new claim takes over; ``[]`` when it must submit anew.

    A FINISHED run whose part was already told -- a verdict or a release stands on the commit -- answers no later
    claim: that claim exists because the part was asked again (``forge request full``, a retryable release).
    Measured 2026-12-22: a red part asked again posted the morning's record a second time and ran nothing. A
    finished run nothing was told of (a crash before its post) is adopted, and so is any run still going.
    """
    ids = cluster.submitted(run)
    if not ids or not cluster.finished(run):
        return ids
    told = any(one.context == run.context and one.state != 'pending' for one in status_history(client, run.sha))
    return [] if told else ids


#: A status description is short on every forge.


def report(client: Client, run: Run, progress: str, lease: timedelta, say: Callable[[str], None]) -> Run:
    """Re-post the owner's claim carrying *progress* when it changed; the run with it recorded."""
    if not progress or progress == run.progress:
        return run
    renewed = dataclasses.replace(run.claim, until=forge_now(client) + lease, progress=progress)
    context = run.context
    try:
        status_post(client, run.sha, context=context, state='pending', description=renewed.description())
    except ForgeCallFailed as failed:  # a missed progress post is not a dead run; the next tick posts it
        say(f'{run_tag(run.platform, run.sha)}: could not post progress: {failed}')
        return run
    return step(run, owner=dataclasses.replace(renewed, progress='').description(), progress=progress)


#: A terminal output refusal, one row per class: ``(class, alarm subject with {sha}, owner, release prefix)``.
#: A declared output is part of the request, so its absence fails the run; an unchanged oversized output is never
#: retried; sealed bytes and their index disagreeing is the environment's.
_OUTPUT_REFUSALS: Final[tuple[tuple[type[Exception], str, Owner, str], ...]] = (
    (MissingOutput, 'the run of {sha} lacks a declared output', Owner.CODE, 'declared outputs missing'),
    (OutputBudgetRefused, 'output budget refused for the run of {sha}', Owner.CODE, 'output budget refused'),
    (OutputIntegrityRefused, 'the run of {sha} failed output integrity', Owner.ENVIRONMENT, 'output integrity refused'),
)


def settle_request(client: Client, run: Run, say: Callable[[str], None]) -> str:
    """A seat's gathered request run settled on its own context: ``success`` on a pass, ``failure`` on a fail.

    Its record is judged by the part rule (:func:`~dev_lab.dev.platformparts.part_of`): an empty or INCONCLUSIVE one
    raises :class:`PartRefusal`, which the caller releases as an error. Returns the state.
    """
    found = part_of(read_record(Path(run.record)))
    host = run.claim.hpc or run.claim.machine
    state = 'success' if found.result is Conclusion.PASS else 'failure'
    description = (
        f'request {"done" if state == "success" else "failed"}: {found.ran} test(s) as a cluster run on {host}'
    )
    said = verdict(description, host=host, record=(run.record, ()))
    status_post(client, run.sha, context=run.request, state=state, description=said)
    say(f'{run_tag(run.platform, run.sha)}: {run.request} settled {state}')
    return state


def release_reason_for(run: Run, why: Exception, alarm: Callable[[Alarm], None]) -> str:
    """Why a run that ran no judged test is released: a missing, over-budget or corrupt declared output alarms.

    A collection that died as a whole is released naming its cause first (:func:`collection_died`). Any other
    refusal (:class:`~lab_commons.hpc.tree.NotSubmitted`: nothing collected, a failed build, a missing
    need) is released naming its build log with the door to read it, whole (the forge cuts a status at 140
    characters; the context names the part), else the part and the whole cause -- never a bare ``no part``, which
    left a requeue loop of ``tests/cargo`` naming neither (live 2026-11-28, every-wall-teaches).
    """
    for kind, subject, owner, prefix in _OUTPUT_REFUSALS:
        if isinstance(why, kind):
            alarm(Alarm(RUN, run.repo_url, subject.format(sha=run.sha[:12]), str(why), context=Context(sha=run.sha)))
            return owned(owner, f'{prefix}: {why}')
    if isinstance(why, RetiredTable):  # fixed AT THE SHA: no retry publishes it, so it settles once
        alarm(
            Alarm(
                RUN, run.repo_url, f'the cluster run of {run.sha[:12]} settled', str(why), context=Context(sha=run.sha)
            )
        )
        return release_reason(ProducerExit.INCONCLUSIVE, outage=None, detail=f': {why}')
    if isinstance(why, PartRefusal) and str(why).startswith(CAUSE):  # the host's: requeued, never the author's red
        return owned(Owner.ENVIRONMENT, f'released: {CAUSE}; {DOOR}')
    if isinstance(why, PartRefusal):  # it ran; its record was refused a part: its own class (dev-lab#644)
        return release_reason(ProducerExit.PART_REFUSED, outage=None, detail=f': {why}')
    if isinstance(why, NoRoom):  # a fact about this HOST: the part stays open to every host (forgeclaim.assess)
        return owned(Owner.SCHEDULING, f'{RETRYABLE} -- this host had no room: {why}')
    log = next((word for word in str(why).split() if word.startswith('log=')), '')  # the build log, named
    door = build_log_door(log)  # the log's key is in its path: the door names only the read (a status is cut at 139)
    cause = ' '.join(str(why).split()) or type(why).__name__
    # A log holds the whole cause and its path fills the cut alone: its context names the part, the status its read.
    detail = (
        f' {log}' + (f' ({door})' if door else '') if log else f': not submitted -- {cause}'
    )  # the context names the part
    if died := collection_died(str(why)):  # the collector's one cause leads: the refusal around it would cut it off
        detail = f': collection failed: {died}'
    return release_reason(ProducerExit.INCONCLUSIVE, outage=None, detail=detail)


def step(run: Run, **changes: object) -> Run:
    """*run* with *changes*, saved to its state file."""
    moved = dataclasses.replace(run, **changes)
    save(moved)
    return moved


def release(client: Client, run: Run, reason: str, say: Callable[[str], None]) -> None:
    """Post *run*'s part ``error`` with *reason*: released for any host to take; a failed post is said."""
    try:
        status_post(client, run.sha, context=run.context, state='error', description=reason)
    except ForgeCallFailed as failed:
        say(f'{run_tag(run.platform, run.sha)} could not release: {failed}')


def lost(run: Run, holder: Claim) -> Alarm:
    """The alarm for *run* losing its claim to *holder*."""
    return Alarm(
        LEASE,
        run.repo_url,
        f'lost the claim on {run.sha[:12]} to {holder.login}@{holder.machine}',
        f'{holder.description()} holds {run.context} now; this run stood down. Its Slurm jobs '
        f'({" ".join(run.job_ids) or "none submitted"}) keep running unless cancelled: scancel them if the '
        'new owner re-runs the commit.',
        context=Context(sha=run.sha),
    )


def orphaned(run: Run, jobs: list[str]) -> Alarm:
    """The alarm for Slurm *jobs* of *run* that no run state recorded."""
    return Alarm(
        LEASE,
        run.repo_url,
        f'orphaned Slurm jobs for {run.sha[:12]}',
        f'jobs {shlex.join(jobs)} run under this account but no run state was recorded, so the tick will not '
        'resubmit. Remedy: scancel them; the next tick submits the run afresh.',
        context=Context(sha=run.sha),
    )


def killed(client: Client, run: Run, jobs: Sequence[Killed], say: Callable[[str], None], tag: str) -> None:
    """Post *jobs* Slurm killed for memory or time as ``slurm/<part>`` ``failure``: counts, the worst used/asked.

    Their own context, so the part's verdict stays the record's; the asks are already learned
    (:meth:`dev_lab.dev.forgeslurm.SlurmCluster.killed`). Nothing killed posts nothing.
    """
    if not jobs:
        return
    say(f'{tag}: killed by Slurm: {"; ".join(one.text() for one in jobs)}')
    words = []
    for state in sorted({one.state for one in jobs}):
        some = [one for one in jobs if one.state == state]
        worst = max(some, key=lambda one: one.used_mb if state == 'OUT_OF_MEMORY' else one.used_s)
        used = (
            f'{worst.used_mb}/{worst.asked_mb} MB' if state == 'OUT_OF_MEMORY' else f'{worst.used_s}/{worst.asked_s} s'
        )
        words.append(f'{len(some)} {state} (worst {worst.job} used/asked {used})')
    description = f'{"; ".join(words)}; next ask learned'[:DESCRIPTION_LIMIT]
    try:
        status_post(client, run.sha, context=f'slurm/{run.platform}', state='failure', description=description)
    except ForgeCallFailed as failed:  # a missed report is not a dead run
        say(f'{tag}: could not post the killed jobs: {failed}')


__provenance__ = ('original',)

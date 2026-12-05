"""The STEPS one ``forge serve`` tick runs after its rounds: alarms, cleanup, hygiene, retention, relock, drift.

Each step is failure-contained -- a forge or disk failure is said or alarmed, never raised into the tick --
so one broken step never stops the others (:func:`dev_lab.dev.forgeserve.serve` calls them in order).
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons.compute.presence import demote
from lab_commons.compute.toolchecks import CHECKS
from lab_commons.hpc.account import ClusterAccount

from dev_lab.dev import ciworkflows, escapes, forgerunstate, forgeship, hostalarm, metrics, retention
from dev_lab.dev._forgeschedule_issues import labeled_issues
from dev_lab.dev.branchpolicy import prune_duty
from dev_lab.dev.breakglass import notices as break_glass
from dev_lab.dev.drift import step as drift_step
from dev_lab.dev.family.watch import step as family_step
from dev_lab.dev.forgealarm import DRIFT, RUN, STORAGE, Alarm
from dev_lab.dev.forgebacklog import alarms as late_reviews
from dev_lab.dev.forgebacklog import declared_wait
from dev_lab.dev.forgeclaim import forge_now
from dev_lab.dev.forgedataruns import serve_step as data_runs
from dev_lab.dev.forgedraft import alarms as idle_drafts
from dev_lab.dev.forgedraft import ready_when_current, upper_ready
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgegates import ready_walls
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgeintegration import alarms as sync_alarms
from dev_lab.dev.forgeintegration import tick as integration_tick
from dev_lab.dev.forgeorphan import alarms as orphans
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgequeue import forge_queue, unadmitted
from dev_lab.dev.forgerequesthost import NEED_VERIFY, answer_malformed
from dev_lab.dev.forgereview import step as review_step
from dev_lab.dev.forgescarce import red_alarms as scarce_red
from dev_lab.dev.forgeschedule import load_schedule, starved_alarms
from dev_lab.dev.forgesecurity import step as security_step
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.forgetidy import load_hygiene
from dev_lab.dev.forgetidy import tidy as issue_tidy
from dev_lab.dev.forgework import Client
from dev_lab.dev.integrator import observe
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.prcontinue import serve_continue_landed
from dev_lab.dev.prcurrent import ready_refusals
from dev_lab.dev.producer import ProducerExit
from dev_lab.dev.relock import carry
from dev_lab.dev.roles import HPC, MERGE, PRUNE, REVIEW, roles_at
from dev_lab.dev.trunkbehind import step as trunk_step

if TYPE_CHECKING:
    from dev_lab.dev.forgeproduce import Produced

__all__ = [
    'cancel_stalled',
    'cancel_strays',
    'demote_unreachable',
    'every_host',
    'exit_on_sigterm',
    'gates_on_light',
    'guard_quota',
    'host_failure',
    'hygiene',
    'pressed',
    'prompt',
    'relock',
    'repo_wide',
    'retain_storage',
    'review',
    'starved',
    'tidy_runs',
]


def cancel_strays(
    slurm: forgerunstate.Cluster, repo: str, seat: ClusterAccount | None, alarm: Callable[[Alarm], object]
) -> None:
    """Cancel this account's forge jobs no run file holds, every tick, runs in flight or not: one alarm, counted."""
    if stray := slurm.strays(forgerunstate.held_names):
        body = f'jobs {" ".join(stray)} carried a forge job name no run file here holds; cancelled'
        alarm(Alarm(RUN, repo, f'{len(stray)} orphaned forge job(s) cancelled on {seat}', body, about='strays'))


def cancel_stalled(
    slurm: forgerunstate.Cluster, repo: str, seat: ClusterAccount | None, alarm: Callable[[Alarm], object]
) -> None:
    """Cancel this account's forge tasks past their stall bound, every tick: one alarm naming each sha and test."""
    if stalled := slurm.stalled():
        body = '\n'.join(one.text() for one in stalled)
        alarm(Alarm(RUN, repo, f'{len(stalled)} stalled forge task(s) cancelled on {seat}', body, about='stalled'))


def starved(
    root: Path,
    repo: str,
    built: Client,
    cards: Sequence[HostCard],
    *,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """A ``starved`` alarm per part NO host admits, read across every card: on the host card, never an issue."""
    schedule = load_schedule(root)
    try:
        queue, _ = forge_queue(root, built, cards, now=forge_now(built), schedule=schedule)
        found = starved_alarms([item for item in queue if unadmitted(item.blocked)], schedule, repo)
        for one in found:
            alarm(one)
    except (ForgeCallFailed, subprocess.CalledProcessError) as failed:
        say(f'[serve] the starved parts were not raised: {failed}')


def prompt(
    root: Path,
    repo: str,
    built: Client,
    *,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
    host: str,
) -> None:
    """The integrator's prompts, each child's behind/conflict report, a red scarce part, a held or late review.

    Each is an alarm on the host card (:mod:`dev_lab.dev.forgehosts`), the one event stream every machine reads
    (``forge queue``), never an issue: the card is rewritten each tick, so a cleared condition leaves it. A forge
    or fetch failure is said, not raised.
    """
    try:
        found = observe(root, repo, statuses=lambda sha: status_list(built, sha))
        policy = load_policy(root)
        light = gates_on_light(root, say=say)
        ticked = integration_tick(root, built, policy, host=host, head_gates=not light)  # claims each auto-sync
        for line in ticked.lines:
            say(f'[serve] integration: {line}')
        for line in ready_when_current(root, built, policy.integration, judge=ready_refusals, gates=ready_walls):
            say(f'[serve] ready-when: {line}')
        for line in upper_ready(root, built, policy.integration, judge=ready_refusals, gates=ready_walls):
            say(f'[serve] upper-ready: {line}')
        if not light:
            security_step(root, built, say=say)  # tests/security on each unjudged head: a merge condition
        glass = break_glass(root, policy, repo)
        red = scarce_red(root, policy.integration, repo, lambda sha: status_list(built, sha))
        for one in (
            *found,
            *sync_alarms(ticked.said, policy, repo, now=forge_now(built)),
            *glass,
            *red,
            *idle_drafts(root, built, policy.integration, repo, now=forge_now(built)),  # D53: waits on its author
            *orphans(root, built, policy.integration, repo, now=forge_now(built)),  # MERGE-OR-DELETE
            *late_reviews(  # a ready head nothing reviewed: the 11-02/03 backlog
                built, policy.integration, repo, now=forge_now(built), wait=declared_wait(root)
            ),
        ):
            alarm(one)
    except (ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        say(f'[serve] the integration queue was not derived: {failed}')


def gates_on_light(root: Path, *, say: Callable[[str], None]) -> bool:
    """Whether a Gitea light runner posts this repo's security and head gates (:func:`ciworkflows.light_gates`).

    User ruling 2026-11-27: then this login-node tick runs neither. A render that cannot be read is said and the tick
    keeps both -- a gate nobody posts would hold every merge.
    """
    try:
        light = ciworkflows.light_gates(root)
    except (OSError, ValueError) as unread:
        say(f'[serve] the gates workflow was not read, so this tick runs security and the head gates: {unread}')
        return False
    if light:
        say(f'[serve] security and the head gates are {ciworkflows.GATES} on the light runner, not this tick')
    return light


def review(root: Path, built: Client, *, say: Callable[[str], None], host: str) -> None:
    """The PR review on EVERY serving host, poller or not, where the family binds ``review`` to ``hpc``.

    The step itself skips a host that cannot run it.
    """
    try:
        policy = load_policy(root)
        if (by := roles_at(root).kind(REVIEW)) != HPC:
            say(f'[serve] review = "{by}": its executor reviews the PRs, never this hpc tick')
            return
    except (OSError, ValueError) as failed:
        say(f'[serve] the PR review did not run: {failed}')
        return
    review_step(root, built, policy=policy, say=say, host=host)


def tidy_runs(
    root: Path,
    client: Callable[[Path], Client],
    repo: str,
    *,
    seat: ClusterAccount | None,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
    spent: Callable[[], bool] = lambda: False,
) -> None:
    """On a cluster -- one artifact writer -- clean its own account's runs until *spent*; a failure only alarms."""
    if seat is None:
        return
    try:
        forgeship.tidy(root, client(root), account=seat.account, say=say, spent=spent)
    except (OSError, ValueError) as why:
        alarm(Alarm(RUN, repo, 'the artifact cleanup failed', str(why)))


def hygiene(root: Path, built: Client, *, say: Callable[[str], None]) -> None:
    """The repo's issue hygiene, on the repo's poller (idempotent: a raced close is a no-op); a failure is said."""
    try:
        for line in issue_tidy(built, load_hygiene(root), integration=load_policy(root).integration):
            say(f'[serve] tidy: {line}')
    except (ForgeCallFailed, ListingIncomplete, ValueError) as failed:
        say(f'[serve] the issue hygiene did not run: {failed}')


def malformed_requests(root: Path, built: Client, *, say: Callable[[str], None]) -> None:
    """Tell each request or ``kind:need verify`` issue whose body is no request the request form, ONCE."""
    label = load_schedule(root).request_label
    try:
        asks = {int(raw['number']): raw for named in (label, NEED_VERIFY) for raw in labeled_issues(built, named)}
        for line in answer_malformed(built, tuple(asks.values()), label=label):
            say(f'[serve] {line}')
    except (ForgeCallFailed, ValueError) as failed:
        say(f'[serve] the malformed-request reply did not run: {failed}')


def retain_storage(
    root: Path,
    repo: str,
    retain: Callable[..., retention.Freed | None],
    *,
    cluster: bool,
    who: str,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
    only_over: bool = False,
    spent: Callable[[], bool] | None = None,
) -> None:
    """The retention pass (*only_over*: the guard's, *spent*: its bound); a failure, or still over pressure, alarms."""
    extra: dict[str, object] = {'only_over': True} if only_over else {}
    try:
        done = retain(root, cluster=cluster, say=say, **extra, **({'spent': spent} if spent else {}))
    except (OSError, ValueError) as why:
        alarm(Alarm(RUN, repo, f'the storage retention pass failed on {who}', str(why)))
        return
    if done is not None and done.over:
        body = done.alarm or f'freed {done.freed_bytes} bytes and {done.freed_files} files; still over pressure'
        named = f': {done.watch}' if done.watch else ''
        alarm(Alarm(STORAGE, repo, f'{who} storage is still near its quota{named}', body))


def guard_quota(
    root: Path,
    repo: str,
    retain: Callable[..., retention.Freed | None],
    *,
    seat: object | None,
    who: str,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """THE QUOTA GUARD, before a cluster seat reads its quota and claims: at the ``pressure`` line retention runs first.

    Past the ``refuse`` line after it the claim admits no files (:func:`dev_lab.dev.quotawatch.admitted_files`) and the
    host card names the line and its door; a workstation seat has no account quota to guard.
    """
    if seat is not None:
        retain_storage(root, repo, retain, cluster=True, who=who, say=say, alarm=alarm, only_over=True)


def pressed(root: Path, repo: str, *, who: str, say: Callable[[str], None], alarm: Callable[[Alarm], object]) -> None:
    """The host-pressure reading (D54) and the escape census (2026-11-03); a failure to read either is said."""
    try:
        hostalarm.step(root, repo, who=who, alarm=alarm)
    except (OSError, ValueError) as why:
        say(f'[serve] the host-pressure reading did not run: {why}')
    try:
        escapes.step(repo, alarm=alarm)  # the second repo of a tick finds nothing new: the scan time moved
    except (OSError, ValueError) as why:
        say(f'[serve] the escape census did not run: {why}')


def relock(
    root: Path, repo: str, built: Client, *, say: Callable[[str], None], alarm: Callable[[Alarm], object]
) -> None:
    """Keep integration's lock at the newest resolution through THE rolling relock (:func:`dev_lab.dev.relock.carry`).

    Only where the forge merges PRs into integration (``pr_merges_since`` declared): there the relock lands like
    any other PR, and nowhere else would it land by itself. A failure is a ``drift`` alarm keyed ``relock`` -- a
    failure, never the ``integration`` prompt, so it pages and counts as a host failure; the next tick tries afresh.
    """
    policy = load_policy(root)
    if not policy.pr_merges_since:
        return
    try:
        pulls = [pull for pull in pr_list(built) if pull.base == policy.integration]
        said = carry(
            root, policy, pulls=lambda: pulls, create=built.pr_create, edit=built.issue_edit, close=built.issue_close,
            now=time.time(),
        )  # fmt: skip
        say(f'[serve] relock: {said}')
    except (ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:  # ValueError: a refused cadence
        subject = f'the {policy.integration} lock could not be relocked'
        alarm(Alarm(DRIFT, repo, subject, f'{failed}\nthe next tick tries afresh', about='relock'))


def repo_wide(
    root: Path,
    repo: str,
    client: Callable[[Path], Client],
    name: str,
    cards: Sequence[HostCard],
    *,
    clock: Callable[[], datetime],
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """The repo-wide passes only the elected poller runs (:func:`dev_lab.dev.forgepoller.polls`).

    In order: open the continuations of landed branches (:mod:`dev_lab.dev.prcontinue`) -- before anything prunes a
    branch whose PR merged -- the prune duty (:func:`dev_lab.dev.branchpolicy.prune_duty`), tidy, the malformed-request
    reply (:func:`malformed_requests`), starve, prompt, relock, the trunk-behind alarm
    (:mod:`dev_lab.dev.trunkbehind`), and the drift census (:mod:`dev_lab.dev.drift`) -- after the relock, so it reads
    what the relock left. The
    family watch is per machine, not here (:func:`family`). The prune duty is the ``prune`` role's, run here only
    where the family binds it to ``hpc`` (:mod:`dev_lab.dev.roles`, D70).
    """
    roles = roles_at(root)
    if roles.kind(MERGE) == HPC:
        serve_continue_landed(root, client(root), say=say, alarm=alarm)
    if (prune := roles.kind(PRUNE)) != HPC:
        say(f'[serve] prune = "{prune}": its executor closes landed PRs, sweeps and prunes, never this hpc tick')
    else:
        prune_duty(root, client(root), repo, now=clock(), say=say, alarm=alarm)
    hygiene(root, client(root), say=say)
    malformed_requests(root, client(root), say=say)
    starved(root, repo, client(root), cards, say=say, alarm=alarm)
    prompt(root, repo, client(root), say=say, alarm=alarm, host=name)
    relock(root, repo, client(root), say=say, alarm=alarm)
    trunk_step(root, repo, client(root), say=say, alarm=alarm, now=clock())  # the trunk behind integration
    data_runs(root, say=say, alarm=alarm)  # a data PR this checkout consumes runs its tests here
    try:
        drift_step(root, repo, say=say, alarm=alarm, now=clock())
    except (OSError, ValueError) as why:
        say(f'[serve] the drift census did not run: {why}')


def every_host(
    root: Path, repo: str, built: Client, *, say: Callable[[str], None], alarm: Callable[[Alarm], object], host: str
) -> None:
    """The passes every serving host runs, poller or not.

    :func:`review` wherever its command can run, and the machine's own family watch
    (:mod:`dev_lab.dev.family.watch`, daily) -- the family is the host's checkouts, so never only the poller's.
    """
    review(root, built, say=say, host=host)
    try:
        family_step(root, repo, say=say, alarm=alarm)
    except (OSError, ValueError) as why:
        say(f'[serve] the family watch did not run: {why}')


def demote_unreachable(produced: Sequence[Produced]) -> None:
    """A part whose infrastructure did not answer (a declared outage) demotes every checked tool it needs here."""
    for one in produced:
        if one.outage:
            tools = sorted(needs_of_row(one.platform) & CHECKS.keys())
            demote(tools, f'{one.platform} at {one.sha[:12]} exited {int(ProducerExit.UNREACHABLE)} (unreachable)')


def _terminated(signum: int, _frame: object) -> None:
    """SIGTERM (a tick at its wall, or ``tick-stop``) runs every ``finally``: producers joined, claims let go."""
    raise SystemExit(128 + signum)


def exit_on_sigterm() -> None:
    """Install :func:`_terminated` (POSIX; only the main thread sets a handler, a thread's serve keeps none)."""
    if os.name != 'nt':
        with contextlib.suppress(ValueError):
            signal.signal(signal.SIGTERM, _terminated)


def host_failure(root: Path, failure: BaseException) -> None:
    """A serve that failed before it posted anything reached nobody as a PR status: one ``host_failure`` line."""
    metrics.record(
        metrics.HOST_FAILURE, root=root, repo=metrics.repo_of(root), rule='serve', reason=type(failure).__name__
    )


__provenance__ = ('original',)

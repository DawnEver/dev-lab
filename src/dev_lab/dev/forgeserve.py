"""THE HARNESS ENTRY -- ``python -m dev_lab.dev.forge serve``, one call that serves a checkout.

ONE SOURCE FOR THE PROTOCOL. A harness used to restate the forge protocol step by step -- tick, run the
claimed argv, watch, publish, route -- and with it this family's venv layout and output tree, so every
protocol change needed a matching harness commit (audit 2026-10-10, item 4). This module owns the
sequence; a harness (a workstation's Scheduled Task, or a cluster account's crontab line under ``flock``)
keeps only scheduling, and calls this. ``forge serve --lock [PATH]`` first takes an exclusive lock
(:func:`dev_lab.dev.servelock.locked`): a second serve on the same lock exits 0 having done nothing.

THE SEQUENCE, in order: read the cluster runs in flight here (:func:`dev_lab.dev.forgerunstate.live`,
a run of another state schema refused); on a cluster seat, let a queued integration run preempt the seat's
runs of other refs (:mod:`dev_lab.dev.forgeyield`); then ROUNDS while any local producer lives -- read what this
host can admit against (below), :func:`dev_lab.dev.forgetick.tick` (flush the outbox, fetch, claim
in rank order while jobs admit), start each claimed cluster part as a run and each claimed LOCAL part
as a producer of its own, and wait one tick period or until a producer ends; then advance every
cluster run one step
(:func:`dev_lab.dev.forgerun.advance`: submit, gather, store declared outputs, publish, route,
release -- whatever is due); on a cluster, clean the artifact stores (:func:`dev_lab.dev.forgeship.tidy`);
run the storage retention pass, every tick (:mod:`dev_lab.dev.retention`; still over quota raises a
``storage`` alarm); publish this host's card; then, ONLY ON THE REPO'S POLLER -- the host holding the poller
lease (:func:`dev_lab.dev.forgepoller.polls`; measured 2026-10-24, every host polling every repo
pegged the forge), every step reading through ONE pass memo (:class:`~dev_lab.dev.forgememo.ReadMemo`) --
close open PRs whose head is on their base (:func:`dev_lab.dev.prlanded.serve_close_landed`),
delete every origin branch integration now contains (:func:`dev_lab.dev._branch_sweep.serve_sweep`), prune merged
idle origin branches (idempotent) (:func:`dev_lab.dev.branchprune.serve_prune`),
prune the records home -- dead shas' records, unit results over budget -- once per interval
(:func:`dev_lab.dev.forgerecords.serve_prune`)
tidy the repo's issues (``forge tidy``, :func:`dev_lab.dev.forgetidy.tidy`), raise the starved parts, prompt
the integrator and relock (below); flush the outbox again.

SERVE IS THE ONE DOOR TO A FULL SUITE (``VERDICTS-FROM-THE-FORGE``): the producer it spawns carries the
claimed part in its environment (:func:`dev_lab.dev.producer.producing`), and a full tier refuses to
run in any process without it.

WHAT THE TICK ADMITS AGAINST (:func:`lab_commons.compute.admission.admit`), read here before it:

* SUPPLY -- a cluster account's standing (:mod:`dev_lab.dev.forgeslurm`); on a box, what its ONE
  ledger can still admit (:func:`dev_lab.dev.forgerounds.supply_now`): the box's capacity after the
  machine file's ``[reserve]`` margins less every claim on it -- each producer this serve runs (it runs in
  the box at its declared demand, :mod:`dev_lab.dev.forgeproduce`) and each interactive ``verify``
  (:mod:`dev_lab.dev.verify`) alike. Named as the card is (:func:`~dev_lab.dev.forgehosts.card_host`).
  The tick TAKES a local part's box claim before it claims the part, and the producer adopts it: the one
  admission is the tick's, so a started part is never box-refused and a refused one posts nothing.
* RUNNING -- each cluster run in flight here, at its learned demand
  (:func:`dev_lab.dev.forgedemand.part_demand`).

SEVERAL LOCAL PARTS AT ONCE, ONE THREAD EACH, and why that shape: ``produce`` already owns one child --
its stream, its beats, its renewals, its release -- and is blocking, so N admitted parts are N calls of
it side by side. A second, multi-child producer loop would restate all of that; detached children
advanced per tick (the cluster's shape) would need a state file per child and a tick that adopts them.
Threads share two things, each behind a lock: the git fetch of the serving checkout (two fetches into
one repository race on its refs, and the tick fetches too) and the host card, published with EVERY live
part's progress. Each job is judged in its own tree, keyed by sha and context, so two jobs of one sha run side by side.

CLAIMING WHILE PRODUCING, and how it ends. A host busy with one part keeps claiming what still fits, a
round per tick period or per producer that ended. A producer STOPPED on purpose
(:mod:`dev_lab.dev.stoprun`) ends the claiming: no round starts after it, the live producers are
waited for, and serve exits -- what a stop means. However a round fails, every producer thread is joined
before serve returns or raises, so no claim is left held by a thread nobody waits for.

A LOCAL PRODUCER HOLDS ITS CLAIM: its output streams prefixed ``[platform@sha8]``, its
claim is renewed (the same claim, ``until`` = the forge's time plus the lease) every third of the
lease while it lives, its host card is published every tick period while it lives (``holds <sha>
<part> producing <minutes>m``, so a busy host never reads STALE), and when it ends with its context
still pending the claim is RELEASED as ``error`` with the reason its exit code names, so nobody
waits out a lease for a dead producer. A CLUSTER part is never a blocking process: each call
advances it and returns (:mod:`dev_lab.dev.forgerun`).

EXIT CODES ARE READ BY ONE CONTRACT, :mod:`dev_lab.dev.producer`: 0/1 a posted PASS/FAIL part,
2 the argv refused, 3 INCONCLUSIVE (released, a human decides), 4 UNREACHABLE infrastructure
(released retryable -- the next tick claims it again; an outage is never a red part), else a crash.
A CONTRACT BREAK FAILS LOUDLY: a produced argv exiting 2 -- what a renamed flag or verb looks like --
is a FAILURE of this call (exit 2) with the argv shown, never a quiet skip.

THE QUEUE DECIDES WHAT IS CLAIMED (:mod:`dev_lab.dev.forgeschedule`). Before the tick a cluster host
reads its standing locally -- its supply, the last day's core-hours, partitions -- and a box probes its own
(:mod:`lab_commons.compute.probe`); the tick claims the best feasible candidate and names why every
other waits. After it, a run whose ref moved on is SUPERSEDED (pending withdrawn, started drained -- and a drained
task is judged by the same stall watch as any other, below); on the poller,
a part no host admits waiting past its class's bound raises a ``starved`` alarm,
read across every host card; and this host's CARD is published on the forge
(:mod:`dev_lab.dev.forgehosts`):
who it is, what it serves, its supply, what it holds with progress, and the queue as it saw it.

THE FORGE PROMPTS THE INTEGRATOR: the repo's poller derives the integration queue
(:func:`dev_lab.dev.integrator.observe`) and raises ONE ``integration`` alarm per row that asks for action -- on the
host card, the event stream ``forge queue`` prints, never an issue (user ruling 2026-11-14: the issue tracker holds
only needs, defects and decisions). No host OWNS integration: whoever holds the lease derives it. The same tick runs
the behind/conflict report on every child branch (:func:`dev_lab.dev.forgeintegration.tick`), and a child
conflicting with integration or past the lane policy's ``behind_max`` joins those rows as one more ``integration``
alarm.

RUNNING IS NOT HEALTHY: every tick on a cluster seat cancels this account's forge tasks whose stream stopped
past their bound, whatever their run (:meth:`dev_lab.dev.forgeslurm.SlurmCluster.stalled`; Ada 2026-10-24..26,
eight tasks held a core 34-41 h each on one hung test), and one alarm names each task's sha and last test.

NOTHING FAILS SILENTLY ON AN UNATTENDED HOST (:mod:`dev_lab.dev.forgealarm`): the forge refusing
the credential, a lease that cannot be renewed, a run that cannot advance, and an account IDLE while
work it could serve is pending each raise an alarm.

On EVERY serving host, poller or not, the PR review (:func:`dev_lab.dev.forgereview.step`): the repo's
declared review command, once per open PR head across hosts (its claim), on a host whose capabilities can run it.

Beside it, the SECURITY step (:func:`dev_lab.dev.forgesecurity.step`): ``tests/security`` once per open PR head
and per integration head, a condition every forge merge waits on.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import lab_commons.launch as _door
from lab_commons.box import Holding, holdings
from lab_commons.box.providers import inventory
from lab_commons.compute.model import Supply
from lab_commons.compute.presence import Presence, declared_versions, refresh
from lab_commons.compute.serves import SERVE_TABLE
from lab_commons.config import section
from lab_commons.hpc.account import ClusterAccount
from lab_commons.log import emit

from dev_lab.dev import forgekeep, forgerunstate, forgesubmit, gpuneeds, retention
from dev_lab.dev._forgebackends import FORGE_SERVE, NotWired, require_producer
from dev_lab.dev._forgeserve_advance import advance_runs
from dev_lab.dev._forgeserve_tidy import rested, tidy_when_due
from dev_lab.dev.forge import NoCredential, Transport, fetch_origin, forge_transport
from dev_lab.dev.forgeaffinity import outside_claims
from dev_lab.dev.forgealarm import (
    AUTH,
    IDLE,
    RUN,
    SEAT,
    UNTAGGED,
    Alarm,
    sound,
)
from dev_lab.dev.forgeclaim import DEFAULT_LEASE, this_machine, this_seat
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgedemand import part_demand
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehosts import RETIRE, card_host, card_owners, read_cards, recording, serving_cards
from dev_lab.dev.forgeintent import reattach
from dev_lab.dev.forgelandfirst import land_first
from dev_lab.dev.forgeoutbox import PostFailed, flush, unprompted_client
from dev_lab.dev.forgepoller import POLL_LEASE_TICKS
from dev_lab.dev.forgeproduce import Produced, produce
from dev_lab.dev.forgerounds import Rounds, box_now, locked_fetch, reserve, supply_now
from dev_lab.dev.forgeschedule import host_weights
from dev_lab.dev.forgeseatrequest import bound_of
from dev_lab.dev.forgeservedeclared import DeclarationRefused, declaration
from dev_lab.dev.forgeservesteps import (
    cancel_stalled,
    cancel_strays,
    demote_unreachable,
    exit_on_sigterm,
    guard_quota,
    host_failure,
    pressed,
)
from dev_lab.dev.forgeserveunread import readable
from dev_lab.dev.forgeslurm import slurm_cluster, standing_of
from dev_lab.dev.forgewait import Box
from dev_lab.dev.forgework import Client
from dev_lab.dev.forgeyield import seat_yields
from dev_lab.dev.hpcaccount.spec import schedule_tick
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.producer import ProducerExit
from dev_lab.dev.testcost import read_budget
from dev_lab.dev.tickholder import phase
from dev_lab.dev.worktreeplace import work_root

__all__ = ['ServeReport', 'main', 'serve']


@dataclass(frozen=True)
class ServeReport:
    """The tick's lines, every local part produced, the cluster runs still in flight, the flush, broken contracts."""

    tick: tuple[str, ...]
    produced: tuple[Produced, ...]
    in_flight: tuple[str, ...]
    published: tuple[str, ...]
    broken: tuple[str, ...]


def _standing(
    cluster: Callable[[], forgerunstate.Cluster],
    repo: str,
    seat: ClusterAccount | None,
    alarm: Callable[[Alarm], object],
) -> tuple[forgerunstate.Cluster | None, forgerunstate.Standing | None, str]:
    """A cluster seat's queue and standing; its strays and stalled tasks cancelled, its untagged jobs alarmed."""
    slurm, standing, why = standing_of(cluster) if seat is not None else (None, None, '')
    if slurm is not None:
        cancel_strays(slurm, repo, seat, alarm)
        cancel_stalled(slurm, repo, seat, alarm)
    if standing is not None and (untagged := standing.facts.get('untagged')):
        body = 'set $LC_HPC_SESSION for every submitter: an untagged job holds a share no session can be throttled by'
        alarm(Alarm(UNTAGGED, repo, f'{untagged} untagged job task(s) on {seat}', body, about=str(seat)))
    return slurm, standing, why


def serve(
    root: Path,
    *,
    client: Callable[[Path], Client],
    machine: str,
    seat: ClusterAccount | None,
    cluster: Callable[[], forgerunstate.Cluster],
    lease: timedelta = DEFAULT_LEASE,
    fetch: Callable[[Path], None] = fetch_origin,
    spawn: Callable[..., Any] = _door.popen,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    say: Callable[[str], None] = emit,
    alarm: Callable[[Alarm], object] = sound,
    renew_s: float | None = None,
    host: str | None = None,
    table: Mapping[str, Any] | None = None,
    supplied: Callable[..., Supply] = supply_now,
    present: Callable[[Path], Mapping[str, Presence]] = lambda here: {
        **refresh(declared_versions(here)),
        **gpuneeds.presences(),
    },
    holding: Callable[[], Sequence[Holding]] = holdings,
    retain: Callable[..., retention.Freed | None] = retention.serve_pass,
    reserving: Callable[..., int | str] = reserve,
    boxed: Callable[[Sequence[Holding]], Box | None] = box_now,
    submit: Callable[[forgerunstate.Run], str] | None = None,
    beside: Callable[[], str] | None = None,
    only: int = 0,
) -> ServeReport:
    """The module docstring's sequence. *table* is the machine file's ``[schedule]`` (weights, tick).

    *present* re-probes this host's tools where due (:func:`lab_commons.compute.presence.refresh`), and reads
    whether its GPU qualifies for :data:`dev_lab.dev.gpuneeds.NEEDS`, before anything reads them; *supplied* is
    what a round admits against
    (:func:`~dev_lab.dev.forgerounds.supply_now`), *holding* the box ledger's claims now, *retain* the
    retention pass, *reserving* what takes a local part's box claim before the tick claims it
    (:func:`~dev_lab.dev.forgerounds.reserve`; none on a cluster seat), *boxed* this box as a round's pass sees
    it (:func:`~dev_lab.dev.forgerounds.box_now`; none on a cluster seat) -- each a seam a test fakes. *submit*
    starts a run still to submit in its own process (:func:`dev_lab.dev.forgesubmit.detach`, the cron tick's);
    ``None`` submits inline (the detached ``--submit`` process itself). *beside* starts the landing, the tidy and the
    sweep in a process of their own (:func:`dev_lab.dev.forgekeep.start`, the cron tick's); ``None`` runs them here.
    """
    repo = origin_url(root)
    raised: list[Alarm] = []  # every alarm this tick, for its host card
    alarm = recording(alarm, raised)

    def refused(why: str) -> None:  # one unreadable run file is skipped and named; the other runs advance
        alarm(Alarm(RUN, repo, 'a live cluster run this tool cannot read', why, about=why.split(maxsplit=1)[0]))

    phase('reading the runs and the declaration')
    runs = list(forgerunstate.live(repo, refused=refused)) if seat is not None else []

    def withheld(why: str) -> None:  # one vendor's undeclared seat count withholds that tool; the rest serves
        tool = why.split(':', 1)[0]
        alarm(Alarm(SEAT, repo, f"{tool} withheld from this host's supply", why, about=tool))

    table, capable, priority, serves, verify, role = declaration(repo, seat, table, withhold=withheld)  # refused: named
    readable(root, client, host=card_host(machine, seat), seat=seat, serves=serves, say=say)  # told on its heads
    tools = {name: one.row() for name, one in inventory(capable, present(root)).items()}
    name, beat_s = card_host(machine, seat), schedule_tick(table)
    fetched = locked_fetch(fetch)  # the tick and every producer fetch into one repository
    poll_s = timedelta(seconds=POLL_LEASE_TICKS * beat_s)
    say(beside()) if beside else land_first(root, client(root), host=name, ttl=poll_s, fetch=fetched, say=say)
    phase('guarding the quota (retention when near it)')
    guard_quota(root, repo, rested(root, retain, clock=clock), seat=seat, who=name, say=say, alarm=alarm)
    phase('reading the cluster standing')
    slurm, standing, why = _standing(cluster, repo, seat, alarm)
    runs, yields = seat_yields(
        root, runs, slurm, client=client, lease=lease, say=say, alarm=alarm,
        outside=outside_claims(lambda: client(root), seat.account if seat else '', repo),
    )  # fmt: skip
    phase('reading host cards and reattaching')
    cards, unbound = serving_cards(root, read_cards(client(root)))  # a seat the family binds no role to never serves
    for card in unbound:
        say(f'[serve] {card.host} is bound to no role of this repo: its card is not read -- {RETIRE} {card.host}')
    for line in reattach(root, client(root), lease=lease, say=say):  # runs a dead serve left journaled
        say(line)
    host_rounds = Rounds(
        root, repo, alarm, runs, slurm=slurm, say=say,
        sized=part_demand(repo, ceiling_gb=standing.ceiling_gb if standing else None),  # above it: never admitted
        supplied=functools.partial(supplied, name=name, standing=standing),
        holding=(lambda: ()) if seat is not None else holding,
        ticking={
            'client': client, 'machine': machine, 'seat': seat, 'lease': lease, 'fetch': fetched, 'host': host,
            'usage': standing.usage if standing else None, 'weights': host_weights(table),
            'cores_held': standing.cores_held if standing else '',
            'request_cap': standing.request_cap if standing else None,
            'owners': card_owners(cards), 'priority': priority, 'serves': serves, 'verify': verify, 'yields': yields,
            'role': role, 'slice_s': beat_s, 'only': only,
            'reserve': None if seat is not None else functools.partial(reserving, root=root),
        },
        carding={
            'client': client, 'machine': machine, 'seat': seat, 'host': host, 'standing': standing, 'table': table,
            'say': say, 'alarms': raised, 'tools': tools, 'priority': priority.row(),
            'serves': serves.parts, 'withholds': sorted(serves.withholds), 'verify': verify, 'role': role,
            'test_s': budget.test if (budget := read_budget()) else 0.0,
            'requests': bound.card() if seat is not None and (bound := bound_of(section(SERVE_TABLE))) else {},
        },
        produce=functools.partial(
            produce, root, client=client, spawn=spawn, clock=clock, say=say, lease=lease,
            renew_s=lease.total_seconds() / 3 if renew_s is None else renew_s, fetch=fetched, beat_s=beat_s,
        ),
        room=(lambda _held: None) if seat is not None else boxed, cards=cards,
    )  # fmt: skip
    host_rounds.opening('claiming and producing')  # a serve inside a long tick reads SERVING, never stale
    rounds, produced = host_rounds.serve(beat_s)
    demote_unreachable(produced)
    runs, card, ticked = host_rounds.runs, host_rounds.card, rounds[-1]
    claimed = host_rounds.claimed
    with host_rounds.walling():  # stopped at the wall here, the card still goes out carrying the alarm
        phase(f'advancing {len(runs)} cluster run(s)')
        runs_from = clock()  # the runs get a period of their own: rounds that ran long never starve them to one
        left = advance_runs(
            root, runs, client=client, machine=machine, seat=seat, lease=lease, slurm=slurm, why=why, say=say,
            alarm=alarm, beat=lambda: card(claimed), submit=submit,
            spent=lambda: clock() >= runs_from + timedelta(seconds=beat_s),
        )  # fmt: skip
        if beside is None:
            tidy_when_due(root, client, repo, retain, seat=seat, who=name, clock=clock, say=say, alarm=alarm)
        phase('reading host pressure')
        pressed(root, repo, who=name, say=say, alarm=alarm)
    if ticked.pending and not claimed and not left:
        alarm(Alarm(IDLE, repo, f'{name} is idle with work pending', ticked.idle()))
    card(claimed)
    if beside is None:
        forgekeep.sweep(root, client, repo, cards, host=name, ttl=poll_s, clock=clock, say=say, alarm=alarm)
    broken = tuple(
        f'{p.platform} {p.sha[:12]}: the producer refused its argv: {" ".join(p.argv)}'
        for p in produced
        if p.returncode == ProducerExit.USAGE
    )
    published = tuple(flush(root, client=client))
    lines = tuple(line for one in rounds for line in one.lines)
    return ServeReport(lines, tuple(produced), tuple(left), published, broken)


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    seat_of: Callable[[], ClusterAccount | None] = this_seat,
) -> int:
    """``serve [--json]``: 0 served, 1 forge or run state failed, 2 contract broke or declaration refused."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge serve', description=__doc__.splitlines()[0])
    parser.add_argument('--lease-hours', type=float, default=DEFAULT_LEASE.total_seconds() / 3600)
    parser.add_argument('--json', action='store_true', help='print the whole report as JSON')
    parser.add_argument('--submit', metavar='RUN', help='submit only this run, under its own lock (forgesubmit)')
    parser.add_argument(
        '--only-request', type=int, default=0, metavar='N',
        help="claim only the requests on PR N's head (a research seat, --run)",
    )  # fmt: skip
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd().resolve() if cwd is None else cwd
    if cwd is None:
        os.chdir(work_root(root))  # the serve reads its venv, never this tree (work_root)

    def build(here: Path) -> Client:
        built = client_for(here, env=env, transport=transport) if env is not None else unprompted_client(here)
        require_producer(built.backend, FORGE_SERVE, f'forge serve of {here}')  # GitHub: Actions alone (2026-11-11)
        return built

    exit_on_sigterm()
    seat = seat_of()
    machine = this_machine()
    if args.submit:
        slurm, _standing, why = standing_of(lambda: slurm_cluster(root, seat))
        tick = functools.partial(advance_runs, root, client=build, machine=machine, seat=seat, slurm=slurm, why=why,
                                 lease=timedelta(hours=args.lease_hours), say=emit, alarm=sound)  # fmt: skip
        return forgesubmit.submit_one(origin_url(root), args.submit, lambda run: tick([run]), emit)
    try:
        report = serve(
            root,
            client=build,
            machine=machine,
            seat=seat,
            cluster=lambda: slurm_cluster(root, seat),
            lease=timedelta(hours=args.lease_hours),
            say=lambda line: emit(line, err=args.json, flush=True),
            submit=functools.partial(forgesubmit.detach, root),
            beside=functools.partial(forgekeep.start, root) if seat is not None and not args.only_request else None,
            only=args.only_request,
        )
    except NoCredential as missing:
        sound(
            Alarm(AUTH, str(root), f'no stored forge credential on {card_host(machine, seat)}', str(missing)), root=root
        )
        emit(f'[serve] {missing}', err=True)
        return 1
    except (DeclarationRefused, ForgeCallFailed, PostFailed, NotWired, forgerunstate.ForeignSchema, OSError) as failed:
        host_failure(root, failed)
        emit(f'[serve] {failed}', err=True)
        return (1, ProducerExit.USAGE)[isinstance(failed, DeclarationRefused)]
    except Exception as defect:
        host_failure(root, defect)
        raise
    if args.json:
        emit(json.dumps(asdict(report), indent=2))
    else:
        for line in (
            *(f'produced {p.platform} {p.sha[:12]} exit={p.returncode}' for p in report.produced),
            *(f'in flight {sha[:12]}' for sha in report.in_flight),
            *report.published,
        ):
            emit(line)
    for line in report.broken:
        emit(f'[serve] CONTRACT BROKEN -- {line}', err=True)
    return ProducerExit.USAGE if report.broken else 0


__provenance__ = ('original',)

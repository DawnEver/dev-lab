"""REQUESTS through the forge -- ``python -m dev_lab.dev.forge tick``, the call any harness tick makes.

ORIGIN IS THE TRIGGER (forge plan, user rulings 2026-10-09). There is no request object: a pushed ref
whose tip lacks a ``tests/<part>`` part IS the request for that part; which parts a tip needs is
DERIVED (:func:`dev_lab.dev.platformparts.derived`): ``base``, and every part a posted part hands to.
EVERY HOST SERVES EVERY CANDIDATE CLASS from one queue -- the integration branch, its PRs, every child
branch the schedule's rule classes, and requests (:mod:`dev_lab.dev.forgeschedule`); the rank orders
it and the admission fits it.
A part is claimed as a pending status with a lease (:mod:`dev_lab.dev.forgeclaim`).

WHAT A TICK DOES, in order: flush the status outbox (:mod:`dev_lab.dev.forgeoutbox`) and the results held offline
(:meth:`dev_lab.dev.forgeunit.ForgeResults.flush`), fetch
``origin``, rank every candidate this box could serve (:mod:`dev_lab.dev.forgeschedule`:
value per cost, each waiting one naming why), CLAIM IN RANK ORDER WHILE JOBS ADMIT
(:func:`lab_commons.compute.admission.admit`: the part's need-set present here, its demand within the supply),
and give each claimed part what produces it: the ONE producer the claimed commit declares
(:func:`dev_lab.dev.platformparts.producer_argv`, ``{part}`` filled; the producer runs it in a tree at
that commit) or a cluster part (:func:`dev_lab.dev.platformparts.cluster_part`). A part
whose producer the repo does not declare is not claimed; its refusal names the pyproject key to add. A
cluster host whose rclone remote is unusable (:func:`dev_lab.dev.artifacts.remote_problem`) claims
no part with declared outputs -- they could exceed ``threshold`` -- and says why; a part with none is
still claimed. It runs nothing itself.

ADMISSION, NOT ONE CLAIM A TICK. Each candidate is a :class:`~lab_commons.compute.model.Job` whose
demand is what its last run of ``(producer, need-set)`` measured; it is admitted when it fits this host's
supply less everything already RUNNING -- on a box, the supply IS what the box ledger can still admit
(:func:`lab_commons.box.providers.box_engine`), so every claim on it is already subtracted -- and less every part
this tick claimed before it. A job that
does not fit is skipped and a smaller lower-ranked one is still claimed; the skipped one waits naming
the resources it lacks (``not admitted: lacking cpu``). Several parts may therefore run on one host at
once, several jobs of one sha among them: each local job is judged in its OWN tree, keyed by sha and
context (:mod:`dev_lab.dev.shatree`).

THE INTEGRATION TIP GOES FIRST (user ruling 2026-11-07, :func:`tip_first`): its parts are considered before
every PR head's, a user-boosted PR and a job this host's ``[priority]`` names among them. After it, PRIORITY IS
ORDERING (:mod:`lab_commons.compute.priority`): a job this host's ``[priority]`` names is considered before every
other; it takes no supply and preempts nothing.

A JOB'S DEMAND IS WHAT IT MEASURED. A BOX part is admitted at exactly what it will declare to the box
(:func:`~lab_commons.compute.learned.box_demand`: the cores it kept busy and its peak with headroom, else
its selection, :func:`~lab_commons.compute.learned.selection_gb` at the ids it is handed), so the
admission and the box's enforced claim are one number -- and ONE CLAIM: given *reserve*, a local part's box
claim is taken before the part is claimed, and its producer adopts it (:mod:`dev_lab.dev.forgetake`).
A CLUSTER part asks what its
last Slurm run measured (:func:`dev_lab.dev.forgedemand.part_demand`).
Where the supply counts ``submits`` (a cluster account), a claim takes one.

A WAIT IS ANSWERED, BOUNDED AND SEEN (:mod:`dev_lab.dev.forgewait`). Given its *box*, a tick tells every part
it does not admit when it could start and protects that start from lower-ranked parts; a part larger than
this box that no live host in *cards* can take is refused on its commit at once, naming the remedy; and a
part ranked but ``not admitted`` is told on ``waits/<part>`` from its first tick.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Self

from lab_commons.compute.learned import learned
from lab_commons.compute.model import (
    REQUEST,
    Candidate,
    Ranked,
    Supply,
    expected_cost,
)
from lab_commons.compute.priority import PRIORITY_TABLE, Priority
from lab_commons.compute.serves import SERVE_TABLE, Serves
from lab_commons.config import config_path, section
from lab_commons.hpc.account import ClusterAccount
from lab_commons.hpc.allocation import RECORD as ALLOCATION
from lab_commons.log import emit

from dev_lab.dev import forgerunstate
from dev_lab.dev._tick_demand import demand_of
from dev_lab.dev._tick_steps import consider, status_flushed, told, whole
from dev_lab.dev.artifacts import remote_problem
from dev_lab.dev.forge import (
    NoCredential,
    Transport,
    UnreadableRemote,
    fetch_origin,
    forge_transport,
)
from dev_lab.dev.forgeaffinity import context_of, covers, declared, deferral, holds, opened, opted_in
from dev_lab.dev.forgebatch import rank
from dev_lab.dev.forgeclaim import (
    DEFAULT_LEASE,
    Claim,
    Work,
    forge_now,
    refuse,
    serving,
    this_machine,
    this_seat,
)
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehosts import HostCard, card_host
from dev_lab.dev.forgeorigin import vouched
from dev_lab.dev.forgeoutbox import unprompted_client
from dev_lab.dev.forgerecords import read_named
from dev_lab.dev.forgerequesthost import request_authors
from dev_lab.dev.forgescarce import unreached
from dev_lab.dev.forgeschedule import candidates, load_schedule, repo_name
from dev_lab.dev.forgeseatrequest import bound_of
from dev_lab.dev.forgesettled import SettledHistories
from dev_lab.dev.forgetake import ClaimPass
from dev_lab.dev.forgeunit import ForgeResults, pending_dir
from dev_lab.dev.forgewait import Box, card_budgets, nowhere
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.spec import load as load_deployment
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.layout import scan_refusal
from dev_lab.dev.partrows import this_platform
from dev_lab.dev.platformparts import derived, origin_url
from dev_lab.dev.retentionheld import account_files_held
from dev_lab.dev.roles import TESTS, Unbound, performs_on, roles_at
from dev_lab.dev.testcost import read_budget
from dev_lab.dev.unproduced import unproduced_waived

__all__ = ['TickReport', 'main', 'tick']


@dataclass(frozen=True)
class TickReport:
    """What a tick saw and did: every request with its state, the ones it claimed, its lines, and the queue.

    *queue* is every candidate still waiting, ranked, each naming what blocks it (:mod:`forgeschedule`).
    """

    work: tuple[Work, ...]
    claimed: tuple[Work, ...]
    lines: tuple[str, ...]
    refused: tuple[str, ...] = ()
    queue: tuple[Ranked, ...] = ()
    #: Why this host cannot write the large artifact store, ``''`` when it can (stated on its host card).
    artifacts: str = ''
    #: The open parts this host could serve -- its needs all present here -- and did not claim: what makes it idle.
    pending: tuple[Work, ...] = ()

    def idle(self) -> str:
        """Why the *pending* parts sat unclaimed: each with its queue row's block, then the tick's refusals.

        Every wall teaches: an idle alarm names each part's own cause (``not admitted: lacking mem_gb (...)``), so
        a reader of the card sees which resource starves the account; only a part no row blocks reads as bare.
        """
        blocks = {(row.candidate.sha, row.candidate.platform): row.blocked for row in self.queue if row.blocked}
        whys = [blocks.get((item.sha, item.platform), '') for item in self.pending]
        named = ', '.join(
            f'{item.ref} {item.sha[:12]} {item.platform}' + (f' -- {why}' if why else '')
            for item, why in zip(self.pending, whys, strict=True)
        )
        told = any(whys)
        refused = '; '.join(self.refused) or ('' if told else 'nothing was claimed')
        return f'{named}: {refused}' if refused else named


class _Said(list[str]):
    """A tick's lines, each said the moment it is added: a pass cut at its wall has already said how far it got.

    Measured 2026-12-03 (Ada): a serve ran its 40-min wall and the cron log held no line of its tick -- the lines
    were said only after the tick returned.
    """

    def __init__(self, say: Callable[[str], None], first: Iterable[str] = ()) -> None:
        super().__init__()
        self._say = say
        self.extend(first)

    def append(self, line: str) -> None:
        super().append(line)
        self._say(line)

    def extend(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.append(line)

    def __iadd__(self, lines: Iterable[str]) -> Self:  # type: ignore[override]
        self.extend(lines)
        return self


def tip_first(ranked: Sequence[Ranked], integration: str) -> tuple[Ranked, ...]:
    """*ranked* with the *integration* ref's parts moved ahead of every other, each side in its own order.

    User ruling 2026-11-07: the integration tip's tests rank ahead of every PR head, user-boosted and
    host-priority ones included; boost and host priority still order everything after it.
    """
    return tuple(sorted(ranked, key=lambda one: one.candidate.ref != integration))


def _parts_first(ranked: Sequence[Ranked], *, seat: bool) -> list[Ranked]:
    """PARTS KEEP THE SEAT: on a cluster seat every request is considered after every part (forgeseatrequest)."""
    return sorted(ranked, key=lambda one: one.candidate.kind == REQUEST) if seat else list(ranked)


def only_request(number: int, found: Sequence[Candidate]) -> list[Candidate]:
    """*found*, or only the requests on PR *number*'s head when *number* is set (a research seat's on-demand pass)."""
    return [one for one in found if not number or (one.kind == REQUEST and one.number == number)]


def _allocation(client: Client) -> str | None:
    """The allocation record's text, ``None`` when absent or unreadable: a research seat then claims no pin."""
    try:
        raw = read_named(client, ALLOCATION)
    except OSError, ForgeCallFailed:
        return None
    return None if raw is None else raw.decode('utf-8')


def _held(root: Path, given: tuple[Mapping[str, str], float] | None, *, seat: bool) -> tuple[Mapping[str, str], float]:
    """*given*, else a seat's own runs (:func:`_seat_runs`); nothing off a seat."""
    if given is not None:
        return given
    return _seat_runs(root) if seat else ({}, 0.0)


def _seat_runs(root: Path) -> tuple[dict[str, str], float]:
    """Every run this seat holds of *root*'s repo, sha -> its status context; and the cores its requests hold."""
    runs = forgerunstate.live(origin_url(root), refused=lambda _why: None)
    return {run.sha: run.context for run in runs}, sum(run.cpu for run in runs if run.request)


def seat_runs_tests(root: Path) -> bool:
    """Whether this cluster seat executes the ``tests`` role of the repo at *root*.

    The family's roles binding decides (:func:`dev_lab.dev.roles.performs_on`) against the seat's ``[deploy] role``;
    an unbound repo, no.
    """
    spec = load_deployment(config_path())
    try:
        return spec is not None and performs_on(roles_at(root), TESTS, spec.role)
    except Unbound:
        return False


def tick(
    root: Path,
    *,
    client: Callable[[Path], Client],
    machine: str,
    seat: ClusterAccount | None,
    lease: timedelta = DEFAULT_LEASE,
    dry_run: bool = False,
    fetch: Callable[[Path], None] = fetch_origin,
    host: str | None = None,
    supply: Supply | None = None,
    running: Sequence[Mapping[str, float]] = (),
    demand: Callable[[Candidate, frozenset[str]], Mapping[str, float]] | None = None,
    usage: Mapping[str, float] | None = None,
    weights: Mapping[str, float] | None = None,
    measured: Mapping[str, Any] | None = None,
    probe: Callable[[Path], str] = remote_problem,
    owners: Mapping[str, Collection[str]] | None = None,
    priority: Priority | None = None,
    authors: Collection[str] | None = None,
    serves: Serves | None = None,
    reserve: Callable[[Work], int | str] | None = None,
    box: Box | None = None,
    cards: Sequence[HostCard] = (),
    verify: Sequence[str] | None = None,
    borrow: bool | None = None,
    allocation: Callable[[Client], str | None] = _allocation,
    runs_tests: bool | None = None,
    yields: Callable[[Candidate], str] | None = None,
    slice_s: float | None = None,
    role: str = '',
    seat_runs: tuple[Mapping[str, str], float] | None = None,
    only: int = 0,
    clock: Callable[[], float] = time.monotonic,
    say: Callable[[str], None] = lambda _line: None,
    cores_held: str = '',
    unsubmitted_held: str = '',
    request_cap: tuple[float, str] | None = None,
) -> TickReport:
    """One tick, in the order the module docstring gives: claim in rank order while jobs admit.

    *supply* is what this host or account has now (:mod:`lab_commons.compute.probe`; default: a box's
    whole capacity); *running* what already runs here and is not in *supply* (a cluster run in flight);
    *demand* a candidate's size (default: what it measured); *usage* the core-hours each run sha12 used
    in the last day (a cluster's ``sacct``; ``None`` meters nothing, so no budget binds);
    *weights* this host's per-repo multipliers; *measured* the repository's last run measurements
    (default: :func:`lab_commons.compute.learned.learned`). *probe* says why a cluster host cannot write the
    repo's large artifact store (default: :func:`dev_lab.dev.artifacts.remote_problem`). Which resources
    this host has is *supply*'s ``present`` (:mod:`lab_commons.compute.probe`): a part whose need-set is not
    all present waits ``not admitted: lacking <resource>``. *owners* is who may vouch
    for each host card (host -> the login that publishes it): a job's ORIGIN host stands only where its
    forge-recorded login is one of them (:func:`dev_lab.dev.forgeorigin.vouched`). *priority* is this
    host's declared ordering (default: its machine file's ``[priority]``, :mod:`lab_commons.compute.priority`):
    a matching candidate is considered before every other, and nothing is set aside for it. *authors* are
    the logins whose requests run here at any served sha (default: the machine file's ``[requests] authors``);
    anyone else's runs only at a sha on the integration branch or the trunk. *serves* is which parts this host
    claims (default: the machine file's ``[serve] parts``, :mod:`lab_commons.compute.serves`): a part its rule
    skips waits, named, for another host. *reserve* takes a local part's box claim before it is claimed (its
    ledger row, or why the box refused it); ``None`` (a cluster seat, a dry run's caller) takes none.
    *box* is this box as the pass sees it (:class:`~dev_lab.dev.forgewait.Box`; ``None`` on a cluster seat) and
    *cards* every host card, read for whether a part too large for this box fits any live host -- and, on a cluster
    seat, which affined accounts are live and free. *verify* is this seat's HPC account affinity -- the contexts it
    produces first (default: its ``[deploy]`` row for this repo, :func:`dev_lab.dev.forgeaffinity.declared`); on a
    cluster seat a covered part is ordered first, and a part another live card covers is deferred
    (:mod:`dev_lab.dev.forgeaffinity`). *borrow* is the user's unexpired ``verify->research`` opt-in (default: the
    allocation record on the forge, read only when a live affined card could defer something). *allocation* reads the
    allocation record (default: the forge's, :func:`_allocation`): a verify seat it holds to named branches considers
    no other candidate, which waits, named (:func:`dev_lab.dev.forgeaffinity.holds`). *runs_tests* says this cluster
    seat executes the repo's test requests (default: :func:`seat_runs_tests`). *yields* is why this seat
    claims no part while its integration run waits queued (:mod:`dev_lab.dev.forgeyield`, user ruling 2026-12-02);
    a part it holds waits, named. ``None`` holds nothing. *slice_s* is the pass's TIME SLICE, counted on *clock* from
    the tick's start (G-REQ-STARVE: a 25 min pass never reached its requests): once spent, no further ref is swept
    for candidates and a part is not considered -- it waits, named (:data:`~dev_lab.dev.forgeschedule.SLICE_SPENT`),
    while every request still is. ``None``: no slice.
    *role* is a cluster seat's ``[deploy] role`` and *seat_runs* every run it holds, sha -> context, with the cores
    its requests hold (default: its run files, :func:`dev_lab.dev.forgerunstate.live`): a verification seat claims a
    request within its ``[serve.requests]`` bound
    (:mod:`dev_lab.dev.forgeseatrequest`, user ruling 2026-12-03), parts first. *only*, a PR number, narrows the
    pass to the requests its head carries (D124(1): a research seat's one on-demand pass, ``forge request --run``).
    *say* hears each line the moment the tick adds it; *unsubmitted_held* names the unsubmitted runs *running* holds.
    *cores_held* is the cluster standing's concurrent-core line (:func:`dev_lab.dev.hpcusage.cores_held`), said
    on a ``cpu`` refusal; ``''`` on a box. *request_cap* is the seat grant's request cap and its source
    (:attr:`lab_commons.hpc.grants.Grant.request_cores`), what its running requests may hold together.
    """
    began = clock()
    lines = _Said(say, status_flushed(root, client))
    fetch(root)
    built = client(root)
    lines += ForgeResults(built, pending=pending_dir(root)).flush()  # results and graves held while offline
    history = SettledHistories(built)  # one read per sha a tick, none once settled (dev_lab.dev.forgesettled)

    login = built.whoami()
    now = forge_now(built)
    serve = serving(host or this_platform(), seat)
    me = Claim(machine, login, now + lease, serve.hpc)
    schedule, repo, policy = load_schedule(root), repo_name(built), load_policy(root)
    found = only_request(
        only,
        vouched(
            candidates(
                root,
                built,
                repo=repo,
                parts=lambda sha: derived(history(sha)),
                schedule=schedule,
                policy=policy,
                now=now,
                say=lines.append,
                spent=lambda: slice_s is not None and clock() - began >= slice_s,
                waived=lambda sha: (
                    unreached(root, built, policy.integration, sha, history(sha))
                    | unproduced_waived(root, sha, history(sha))
                ),
                history=history.fresh,
            ),
            owners or {},
        ),
    )
    cores = 1 if serve.hpc else os.cpu_count() or 1
    learned_now = learned(origin_url(root)) if measured is None else measured
    cost = expected_cost(learned_now, schedule.prior_cost_h, cores=cores)
    room = supply or whole(machine or 'this host', cluster=bool(serve.hpc))
    sized = demand or demand_of(root, cluster=bool(serve.hpc), history=history, room=room)
    taken = ClaimPass(
        root, built, serve, me, now, schedule, usage, dry_run, repo=repo, supply=room,
        size=sized, unsubmitted_held=unsubmitted_held,
        taken=list(running), trunks=(policy.integration, policy.trunk),
        authors=frozenset(request_authors() if authors is None else authors),
        store_why=probe(root) if serve.hpc else '', history=history,
        serves=serves or Serves.of(section(SERVE_TABLE)), reserve=reserve, box=box, test_budget=read_budget(section),
        budgets=lambda needs: card_budgets(cards, needs, me=card_host(machine, seat), now=now),
        files_held=account_files_held if serve.hpc else lambda: '', seat_role=role,
        request_bound=bound_of(section(SERVE_TABLE)) if serve.hpc else None,
        seat_runs=dict((held := _held(root, seat_runs, seat=bool(serve.hpc)))[0]), request_cores=held[1],
        cores_held=cores_held, request_cap=request_cap, allocation=(record := allocation(built) if serve.hpc else None),
        runs_tests=bool(serve.hpc) and (seat_runs_tests(root) if runs_tests is None else runs_tests),
    )  # fmt: skip
    favored = (priority or Priority.of(section(PRIORITY_TABLE))).matches
    mine = (declared(config_path(), origin_url(root)) if verify is None else tuple(verify)) if serve.hpc else ()
    ranked = rank(found, {repo: schedule}, now, cost_h={repo: cost}, weights=weights,
        priority=lambda one: favored(one) or covers(mine, context_of(one)),
    )  # fmt: skip
    # INTEGRATION PREEMPTS PR RUNS ON ITS SEAT (dev_lab.dev.forgeyield): what *yields* holds waits, named
    ranked = opened(
        tip_first(_parts_first(ranked, seat=bool(serve.hpc)), policy.integration), yields or (lambda _one: ''), lines
    )
    if serve.hpc:  # A RETURNING VERIFY SEAT OPENS STEP BY STEP, THEN HPC ACCOUNT AFFINITY: a workstation is never gated
        if mine and seat is not None:  # the narrowing is of verify accounts; a research seat runs its assigned pins
            ranked = opened(ranked, holds(record, seat.account, repo, now), lines)
        opted = (not mine and opted_in(built, now)) if borrow is None else borrow
        taken.defer = deferral(cards, now=now, borrow=opted, mine=mine, here=taken, me=card_host(machine, seat))
    consider(taken, ranked, slice_s, lambda: clock() - began)
    answered = set()
    answers = [
        (key, one, nowhere(asked, seen, cards, me=machine, now=now)) for key, (one, asked, seen) in taken.unfit.items()
    ]
    answers += [(key, one, why) for key, (one, why) in taken.starving.items()]  # no host's test budget fits it
    for key, one, why in answers:
        if why and not dry_run and key not in answered:
            done = refuse(built, one, why)
            answered.add(key)
            taken.work = [done if item is one else item for item in taken.work]
            taken.pending = [item for item in taken.pending if item is not one]
            lines.append(f'refused {one.context} {one.ref}@{one.sha[:12]}: {why}')
    taken.queue = [item for item in taken.queue if item.candidate.key not in answered]
    if not dry_run:
        lines += told(built, taken, history=history, hours=schedule.request_unadmitted_hours, cards=cards, room=room,
                       me=machine or login, now=now)  # fmt: skip
    work, claimed, refused, queue = taken.work, taken.claimed, taken.refused, taken.queue
    for item in work:
        who = f' by {item.holder.login}@{item.holder.machine or "-"}' if item.holder else ''
        lines.append(f'{item.state:<7} {item.context:<14} {item.ref}  {item.sha[:12]}{who}')
    for item in claimed:
        how = f'a cluster run as {serve.hpc}' if item.cluster else shlex.join(item.argv)
        lines.append(f'produce {item.context}: {how}')
    lines += [f'refused {reason}' for reason in refused]
    lines += [f'waiting {item.candidate.key}: {item.blocked}' for item in queue if item.blocked]
    lines += [f'artifacts {taken.store_why}'] if taken.store_why else []
    return TickReport(
        tuple(work),
        tuple(claimed),
        tuple(lines),
        tuple(refused),
        tuple(queue),
        taken.store_why,
        tuple(taken.pending),
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge tick', description=__doc__.splitlines()[0])
    parser.add_argument('--dry-run', action='store_true', help='list the requests and their state; claim nothing')
    parser.add_argument(
        '--lease-hours', type=float, default=DEFAULT_LEASE.total_seconds() / 3600, help='how long a claim holds'
    )
    parser.add_argument('--json', action='store_true', help='print every request and what was claimed as JSON')
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] = fetch_origin,
    seat_of: Callable[[], ClusterAccount | None] = this_seat,
    host: str | None = None,
) -> int:
    """``tick [--dry-run] [--lease-hours H] [--json]``; exit 1 when the forge fails."""
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd

    def build(here: Path) -> Client:
        return client_for(here, env=env, transport=transport) if env is not None else unprompted_client(here)

    seat = seat_of()
    try:
        report = tick(
            root,
            client=build,
            machine=this_machine(),
            seat=seat,
            lease=timedelta(hours=args.lease_hours),
            dry_run=args.dry_run,
            fetch=fetch,
            host=host,
        )
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[tick] {failed}', err=True)
        return 1
    if args.json:
        payload = {
            'work': [
                {'ref': item.ref, 'sha': item.sha, 'platform': item.platform, 'state': item.state}
                | {'holder': item.holder.description() if item.holder else None}
                for item in report.work
            ],
            'claimed': [
                {'ref': item.ref, 'sha': item.sha, 'platform': item.platform, 'argv': list(item.argv)}
                for item in report.claimed
            ],
            'refused': list(report.refused),
        }
        emit(json.dumps(payload, indent=2))
    else:
        for line in report.lines:
            emit(line)
    # The per-workstation tick is the layout scan's heartbeat (DECLARED-LAYOUT / NO-BACKUP-COPIES): the live
    # checkout, not the forge's fresh per-sha tree, is where an ignored copy accumulates. Said, never claimed on.
    if (layout_refusal := scan_refusal(root)) is not None:
        emit(f'[tick] {layout_refusal}', err=True)
    return 0


__provenance__ = ('original',)

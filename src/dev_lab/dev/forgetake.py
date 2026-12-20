"""THE CLAIM PASS of a tick (:mod:`dev_lab.dev.forgetick`): walk the ranked queue, claim each candidate that admits.

Each candidate becomes a :class:`~lab_commons.compute.model.Job` carrying its need-set and its origin
(login, vouched host, session) -- a part's need-set from its name, a REQUEST's from the producer its sha
declares (:mod:`dev_lab.dev.forgerequest`). A job whose OWN commit is defective -- its declaration
refused, a request name it does not declare, or a producer NO host kind can build -- is refused on that
commit's own context once (:func:`dev_lab.dev.forgeclaim.refuse`) and never queued; a table this kit
does not know is the serving host's defect, so that sha waits. Any other job is blocked by this host's
kind lacking its producer, its ref's budget, or admission -- and otherwise
claimed, its demand then counted as running for every later candidate
(:func:`lab_commons.resources.admits`).

ON A BOX THE LEDGER DECIDES LAST, AND ONCE: a local part is claimed only after its box claim is TAKEN
(*reserve*, :func:`dev_lab.dev.forgerounds.reserve`) at exactly the demand its producer declares; the
producer adopts that row, so a started part is never refused by the same box a moment later. A part the
ledger refuses posts nothing -- it stays open and waits ``not admitted`` -- so no false ``error`` is published.

ON A BOX A WAIT IS BOUNDED AND SAID (:mod:`dev_lab.dev.forgewait`): a part the box does not admit is told its
outlook -- larger than the box (``never fits``, kept in :attr:`ClaimPass.unfit` for the tick to answer), its
earliest start and the claims that end first, or no start while the room is used outside the ledger -- and a
part with a start is PROTECTED: a lower-ranked one is claimed past it only when that does not delay its start
(:meth:`~dev_lab.dev.forgewait.Box.delays`, the ledger's backfill rule), so a stream of small parts never
starves a large one.

ON A CLUSTER SEAT ``cpu`` IS THE CONCURRENT-CORE CEILING (U-HPC-CONCURRENT, user rulings 2026-12-03: "not a 24 h
total -- at most 16 cores at once", and 2026-12-04: 16 because verification's main job is testing, no cap on a
research account): the supply's ``cpu`` is each ceilinged grant's ``concurrent_cores`` -- a grant override, else
its Slurm account's MEASURED ``GrpTRES`` cpu (user 2026-12-10), else its declared ``cores``, else 16 on
``verification`` -- less what its pending and running tasks hold
(:func:`lab_commons.hpc.plan.headroom`), and a ``cpu`` refusal names the ceiling, the use
(:attr:`ClaimPass.cores_held`) and the door (:data:`CORES_DOOR`). A test REQUEST (outside CI) is held to its own
field, the seat grant's ``request_cores`` (:attr:`ClaimPass.request_cap`,
:func:`dev_lab.dev.forgeseatrequest.seat_refusal`).
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from lab_commons.box import Claim as BoxClaim
from lab_commons.box import release
from lab_commons.compute.admission import Admission
from lab_commons.compute.learned import BOX_WALL_S
from lab_commons.compute.model import REQUEST, Candidate, Job, Ranked, Resources, Schedule, Supply
from lab_commons.compute.probe import OS_NAMES
from lab_commons.compute.serves import EVERY, Serves
from lab_commons.hpc.declared import OutdatedKit
from lab_commons.hpc.needsets import declared_at
from lab_commons.resources import admits

from dev_lab.dev.forgeaffinity import DEFERRED
from dev_lab.dev.forgecarry import docs_only, part_standing
from dev_lab.dev.forgeclaim import (
    CLAIMABLE,
    DONE,
    MINE,
    REFUSED_AT_COMMIT,
    Claim,
    Serving,
    Work,
    assess,
    claim,
    refuse,
)
from dev_lab.dev.forgecoalesce import behind
from dev_lab.dev.forgerequest import (
    CASE,
    CONTEXT_PREFIX,
    TESTS,
    Declared,
    UndeclaredRequest,
    declared_request,
    unreachable_source,
    unreproducible,
    unserved,
)
from dev_lab.dev.forgerequesthost import untrusted
from dev_lab.dev.forgeschedule import NO_HOST, NOT_ADMITTED, held, over_budget
from dev_lab.dev.forgeseatrequest import (
    RequestBound,
    pinned_seat,
    pinned_task,
    role_refusal,
    seat_collect,
    seat_refusal,
)
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgewait import RESEARCH_SEAT_DOOR, Box, Outlook
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.spec import RESEARCH
from dev_lab.dev.partproducer import work_producer
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.platformparts import UndeclaredPart, cluster_part, part_context
from dev_lab.dev.testcost import Budget, beyond_budget, fits_nowhere, part_costs

__all__ = ['CORES_DOOR', 'ClaimPass', 'seat_runs', 'skips']

#: What a part refused ``cpu`` under a grant's concurrent-core ceiling may do: wait, or raise the declared ceiling.
CORES_DOOR: Final = (
    "it starts as held cores end; the ceiling is the account's MEASURED GrpTRES cpu (sacctmgr, user 2026-12-10) -- "
    'only the cluster raises it; a lower one is a [[hpc.grant]] concurrent_cores override in hosts-config family.toml'
)


def skips(serves: Serves, kind: str, needs: Collection[str]) -> str:
    """Why this host claims no *kind* candidate needing *needs*; ``''`` when it may.

    A part answers to the whole ``[serve]`` rule. A request is no part, so ``parts`` never skips it -- but a WITHHELD
    resource is never this host's forge work at all: a light workstation's JMAG serves no request either (user
    ruling 2026-10-28).
    """
    return serves.skips(needs) if kind != REQUEST else Serves(EVERY, serves.withholds).skips(needs)


@dataclass
class ClaimPass:
    """The claim pass over the ranked queue: each candidate that admits is claimed, the rest say why not."""

    root: Path
    client: Client
    serve: Serving
    me: Claim
    now: datetime
    schedule: Schedule
    usage: Mapping[str, float] | None
    dry_run: bool
    repo: str
    supply: Supply
    size: Callable[[Candidate, frozenset[str]], Mapping[str, float]]
    taken: list[Mapping[str, float]] = dataclasses.field(default_factory=list)  # what runs, then each claim
    store_why: str = ''  # why the large artifact store is unusable here; '' when it is usable
    declarations: dict[str, str] = dataclasses.field(default_factory=dict)  # sha -> why its declaration is refused
    unservable: set[str] = dataclasses.field(default_factory=set)  # keys whose producer this host kind cannot build
    history: Callable[[str], Sequence[CommitStatus]] = lambda _sha: ()  # every status of a sha, read once a tick
    work: list[Work] = dataclasses.field(default_factory=list)
    claimed: list[Work] = dataclasses.field(default_factory=list)
    refused: list[str] = dataclasses.field(default_factory=list)
    queue: list[Ranked] = dataclasses.field(default_factory=list)
    pending: list[Work] = dataclasses.field(default_factory=list)  # left open here that this host could claim
    admitted: dict[str, tuple[Job, Admission]] = dataclasses.field(default_factory=dict)
    requests: dict[tuple[str, str, tuple[str, ...]], Declared] = dataclasses.field(
        default_factory=dict
    )  # (sha, name, paths)
    trunks: tuple[str, ...] = ()  # origin refs whose code runs for any requester (X1)
    authors: frozenset[str] = frozenset()  # whose requests run here at any served sha (X1)
    reached: dict[str, str] = dataclasses.field(default_factory=dict)  # sha -> why a git source is unreachable here
    serves: Serves = dataclasses.field(default_factory=Serves)  # [serve] parts: a skipped part waits for another host
    #: This host's declared test budget (:func:`dev_lab.dev.testcost.read_budget`); None places nothing by cost.
    test_budget: Budget | None = None
    #: A part's measured seconds per test id (:func:`dev_lab.dev.testcost.part_costs`), injectable for a control.
    part_costs: Callable[[str, str], Mapping[str, float]] = part_costs
    #: Every OTHER live host's ``[test_budget] test`` (seconds; its card carries it as ``test_s``) that would claim a
    #: need-set (``0``: none declared; ``None``:
    #: the hosts are unknown) -- what tells a part over this budget whether any host fits it at all.
    budgets: Callable[[frozenset[str]], Mapping[str, float] | None] = lambda _needs: None
    #: Parts NO live host's test budget fits, by candidate key, with that answer: the tick refuses them.
    starved: dict[str, tuple[Candidate, str]] = dataclasses.field(default_factory=dict)
    #: Takes a LOCAL part's box claim before it is claimed: its ledger row, or why the box refused (None: no box).
    reserve: Callable[[Work], int | str] | None = None
    #: This box as the pass sees it (None: a cluster seat): what tells a waiting part its outlook and protects it.
    box: Box | None = None
    #: Why a cluster seat defers a candidate to the affined accounts (:mod:`dev_lab.dev.forgeaffinity`); '' claims.
    defer: Callable[[Candidate], str] = lambda _wanted: ''
    #: Who holds a cluster account's files (:func:`dev_lab.dev.retentionheld.files_held`), counted once per pass and
    #: only for a ``files`` refusal: ``lacking files`` alone read as a silent stall (v1 #1 61252).
    files_held: Callable[[], str] = lambda: ''
    #: Each grant's concurrent-core ceiling against its pending and running cores
    #: (:func:`dev_lab.dev.forgeslurm.cores_held`), said with its door on a cluster ``cpu`` refusal (U-HPC-CONCURRENT).
    cores_held: str = ''
    #: Whether the family's roles binding names THIS cluster seat's grant role as the repo's ``tests`` executor
    #: (:func:`dev_lab.dev.roles.performs_on`, D73): only then does the seat run the repo's test requests.
    runs_tests: bool = False
    _held: str | None = None
    #: A cluster seat's ``[deploy] role``: only a verification seat claims a request (ruling 2026-12-03).
    seat_role: str = ''
    #: A cluster seat's ``[serve.requests]`` bound (:mod:`dev_lab.dev.forgeseatrequest`); None: it runs no request.
    request_bound: RequestBound | None = None
    #: The seat grant's request cap and its source (:attr:`lab_commons.hpc.grants.Grant.request_cores`): what every
    #: running request may hold together (user 2026-12-10: 16 outside CI); ``None``: no cap (a box).
    request_cap: tuple[float, str] | None = None
    #: Every run this cluster seat holds, sha -> its status context, kept current as the pass claims.
    seat_runs: dict[str, str] = dataclasses.field(default_factory=dict[str, str])
    #: The key of a part this pass left waiting for room on the cluster seat ('': none): requests then wait.
    parts_waiting: str = ''
    #: The cores this cluster seat's running requests hold, counting the requests this pass claims.
    request_cores: float = 0.0
    #: The allocation record's text (:data:`lab_commons.hpc.allocation.RECORD`): which task each research seat runs.
    allocation: str | None = None
    ahead: list[tuple[str, Mapping[str, float]]] = dataclasses.field(default_factory=list)  # (key, demand) to protect
    over: dict[str, tuple[Candidate, Mapping[str, float], Outlook]] = dataclasses.field(default_factory=dict)

    @property
    def unfit(self) -> dict[str, tuple[Work, Mapping[str, float], Outlook]]:
        """Every open part larger than this box: its work, its demand and its outlook, by candidate key."""
        works = {(one.sha, one.platform): one for one in self.work if one.state in CLAIMABLE}
        return {
            key: (works[wanted.sha, wanted.platform], demand, seen)
            for key, (wanted, demand, seen) in self.over.items()
            if (wanted.sha, wanted.platform) in works
        }

    @property
    def starving(self) -> dict[str, tuple[Work, str]]:
        """Every open part no live host's test budget fits: its work and the answer, by candidate key."""
        works = {(one.sha, one.platform): one for one in self.work if one.state in CLAIMABLE}
        return {
            key: (works[wanted.sha, wanted.platform], why)
            for key, (wanted, why) in self.starved.items()
            if (wanted.sha, wanted.platform) in works
        }

    def consider(self, item: Ranked) -> None:
        """Assess *item*, claim it when nothing blocks it, and keep it in the queue while it waits."""
        wanted = item.candidate
        context = wanted.ref if wanted.kind == REQUEST else part_context(wanted.platform)
        state, holder = assess(self.history(wanted.sha), context, me=self.me, now=self.now, newest=True)
        one = Work(wanted.ref, wanted.sha, wanted.platform, state, holder, request=context, scope=wanted.scope)
        blocked, needed = '', frozenset[str]()
        if state in CLAIMABLE and wanted.kind != REQUEST:  # DOCS-ONLY-CARRIES: no claim, no run
            one, blocked = self._carried(one, context)
        if one.state in CLAIMABLE and not blocked:
            try:
                one, blocked = self._own(one, wanted)
            except OutdatedKit as why:  # this host's defect: the sha waits for a kit that reads it
                blocked = str(why)
            if blocked.startswith(REFUSED_AT_COMMIT) and not self.dry_run:
                self.work.append(refuse(self.client, one, blocked.removeprefix(REFUSED_AT_COMMIT).strip()))
                return
            if not blocked:
                blocked, needed = self._blocked(wanted)
        if one.state in CLAIMABLE and not blocked and self.dry_run:
            self._took(wanted, needed)
        elif one.state in CLAIMABLE and not blocked:
            one, blocked = self._take(one, wanted, needed)
        self.work.append(one)
        if one.state in CLAIMABLE:
            self.queue.append(dataclasses.replace(item, blocked=blocked))
            skipped = wanted.kind != REQUEST and skips(self.serves, wanted.kind, needs_of_row(wanted.platform))
            skipped = skipped or blocked.startswith(DEFERRED)  # its affined accounts serve it: not idle work here
            if not held(blocked) and not skipped and wanted.key not in self.unservable and self._servable(wanted):
                self.pending.append(one)

    def _carried(self, one: Work, context: str) -> tuple[Work, str]:
        """DOCS-ONLY-CARRIES: *one* and why it is never claimed (``''``: it runs itself).

        A settled source's verdict is posted on *one* (outside a dry run), which comes back settled (``DONE``).
        """
        carry = docs_only(self.root, one.sha, part_standing(self.history, context, self.now))
        if carry is None:
            return one, ''
        if carry.verdict is not None and not self.dry_run:
            carry.post(self.client, one.sha, one.platform)
            one = dataclasses.replace(one, state=DONE)
        return one, carry.hold

    def _servable(self, wanted: Candidate) -> bool:
        """Whether every need of *wanted* is present on this host (an unreadable request declaration: no)."""
        return (needs := self.need_set(wanted)) is not None and needs <= self.supply.present

    def need_set(self, wanted: Candidate) -> frozenset[str] | None:
        """The need-set of *wanted*; ``None`` when its request declaration is unreadable."""
        try:
            return self._needs(wanted)
        except UndeclaredRequest, OutdatedKit:
            return None

    def _declared(self, wanted: Candidate) -> Declared:
        """A request's producer as its sha declares it, read once a tick; raises :class:`UndeclaredRequest`."""
        key = (wanted.sha, wanted.producer, wanted.paths)
        if key not in self.requests:
            self.requests[key] = declared_request(self.root, wanted.sha, wanted.producer, wanted.paths)
        return self.requests[key]

    def _needs(self, wanted: Candidate) -> frozenset[str]:
        """The need-set: a request's as its producer declares it, a part's as its name spells it."""
        return self._declared(wanted).needs if wanted.kind == REQUEST else needs_of_row(wanted.platform)

    def _job(self, wanted: Candidate, needed: frozenset[str]) -> Job:
        producer = wanted.producer if wanted.kind == REQUEST else wanted.platform
        return Job(self.repo, wanted.sha, producer, needed)

    def _own(self, one: Work, wanted: Candidate) -> tuple[Work, str]:
        """*one* with what produces it here, and why not (``''``: it is producible here).

        The commit's OWN defect is prefixed :data:`REFUSED_AT_COMMIT`: a request name its sha does not declare,
        a part's declaration refused, or neither host kind able to build the part's producer (a box needs
        ``produce``, a cluster ``hpc install``). Only this host's kind lacking it is no such defect: another kind
        serves it. A declaration this kit is too old to read raises :class:`OutdatedKit` for the caller.
        """
        if wanted.kind == REQUEST:
            return self._own_request(one, wanted)
        if self.serve.hpc and (holder := self.seat_runs.get(one.sha, '')).startswith(CONTEXT_PREFIX):
            return one, f'waiting: {holder} holds this seat for its commit; a request run shares its cluster tree'
        if one.sha not in self.declarations:
            self.declarations[one.sha] = declared_at(self.root, one.sha)[1]
        if self.declarations[one.sha]:
            return one, f'{REFUSED_AT_COMMIT} {self.declarations[one.sha]}'
        try:
            return work_producer(self.root, one, hpc=bool(self.serve.hpc)), ''
        except (UndeclaredPart, FileNotFoundError) as here:
            try:
                work_producer(self.root, one, hpc=not self.serve.hpc)
            except (UndeclaredPart, FileNotFoundError) as there:
                return one, f'{REFUSED_AT_COMMIT} {NO_HOST} can produce {one.context}: {here}; {there}'
            self.unservable.add(wanted.key)
            return one, f'this host cannot produce {one.context}: {here}'

    def _own_request(self, one: Work, wanted: Candidate) -> tuple[Work, str]:
        """A request: refused at its commit when no host could ever reproduce it, waiting while THIS host cannot.

        The commit's own defects -- a sha origin does not serve, an undeclared producer, no lock -- are
        refused on its context. This host's -- a cluster seat for any but the test requests it executes, an author
        it does not run for off the trunks, a git source it cannot fetch -- leave it waiting, named, for a host that
        can.
        """
        why, declared = wanted.refused or unserved(self.root, one.sha), None
        try:
            declared = self._declared(wanted)
        except UndeclaredRequest as undeclared:
            why = why or str(undeclared)
        why = why or unreproducible(self.root, one.sha)
        if why or declared is None:
            return one, f'{REFUSED_AT_COMMIT} {why}'
        if why := self._not_here(one, wanted, declared):
            self.unservable.add(wanted.key)
            return one, why
        one = dataclasses.replace(one, argv=declared.argv, producer=declared.name, wall_s=round(declared.wall))
        if self.serve.hpc:  # a Slurm run on the part path, its selection the collect (dev_lab.dev.forgeseatrequest)
            part = cluster_part(self.root, one.sha)
            outputs = declared.outputs if declared.name == CASE else part.outputs  # a case ships its own (D9)
            part = dataclasses.replace(part, collect=seat_collect(wanted.paths), outputs=outputs)
            one = dataclasses.replace(one, cluster=part)
        return one, ''

    def _not_here(self, one: Work, wanted: Candidate, declared: Declared) -> str:
        """Why THIS host does not run the request *one* (producing *declared*), ``''`` when it does.

        A cluster seat runs the repository's own test producer (:data:`TESTS`) over a linux need-set, and only
        when the family's roles binding names the seat's grant role as the repo's ``tests`` executor
        (:attr:`runs_tests`) -- or, on a research seat, when the request is pinned to it (``forge request
        tests --seat <account>``, user ruling 2026-12-03, #705). A research seat pinned so also runs the declared
        case entry (:data:`CASE`, ``forge request case --seat <account>``, PROPOSED D9). Every other request waits
        for a host off the cluster. The seat's role, the allocation record and its ``[serve.requests]`` bound then
        decide (:meth:`_seat_refusal`); trust and reachability apply alike (its sources probed once a tick).
        """
        if self.serve.hpc:
            pinned_here = self.seat_role == RESEARCH and bool(pinned_seat(wanted.labels))
            if not seat_runs(declared, runs_tests=self.runs_tests or pinned_here, pinned_here=pinned_here):
                return f'{NO_HOST} on a cluster seat runs a request'
            if why := self._seat_refusal(wanted, declared):
                return why
        if why := untrusted(self.root, one.sha, wanted.origin, trunks=self.trunks, authors=self.authors):
            return why
        if one.sha not in self.reached:
            self.reached[one.sha] = unreachable_source(self.root, one.sha)
        return self.reached[one.sha]

    def _seat_refusal(self, wanted: Candidate, declared: Declared | None = None) -> str:
        """Why THIS cluster seat does not claim the request *wanted* (producing *declared*) now, ``''`` when it does.

        Ruling 2026-12-03; *declared* defaults to the request's declaration read now.
        """
        account = self.serve.hpc.rpartition('/')[2]
        pin = pinned_seat(wanted.labels)
        task = pinned_task(wanted.labels)
        if why := role_refusal(self.seat_role, account, pin, task=task, record=self.allocation, now=self.now):
            return why
        return seat_refusal(
            self.request_bound, declared or self._declared(wanted), sha=wanted.sha, runs=self.seat_runs,
            parts_waiting=self.parts_waiting, held_cores=self.request_cores, cap=self.request_cap,
        )  # fmt: skip

    def _blocked(self, wanted: Candidate) -> tuple[str, frozenset[str]]:
        """Why *wanted* is not claimed (``''``: it admits), and the resource names it needs."""
        needed = self._needs(wanted)
        why = (
            skips(self.serves, wanted.kind, needed)
            or self.defer(wanted)
            or behind(self.root, wanted, self.schedule, self.history, self.now)
            or over_budget(self.root, wanted, self.schedule, self.usage)
            or self._beyond_test_budget(wanted)
            or self._admission(wanted, needed)
        )
        return why, needed

    def _beyond_test_budget(self, wanted: Candidate) -> str:
        """A part holding a test measured over this host's ``[test_budget]`` waits for a host that fits it (H1).

        When no live host's budget fits it either (:func:`~dev_lab.dev.testcost.fits_nowhere`), it is kept in
        :attr:`starved` with that answer, for the tick to refuse on its commit -- never a silent, endless wait.
        """
        if wanted.kind == REQUEST:
            return ''
        costs = self.part_costs(self.repo, wanted.platform)
        why = beyond_budget(costs, self.test_budget, part=wanted.platform)
        if not why or self.test_budget is None:
            return why
        others = self.budgets(needs_of_row(wanted.platform))
        everyone = None if others is None else {'this host': self.test_budget.test, **others}
        if nowhere := fits_nowhere(costs, everyone, part=wanted.platform):
            self.starved[wanted.key] = (wanted, nowhere)
            return nowhere
        return why

    def _admission(self, wanted: Candidate, needed: frozenset[str]) -> str:
        job, demand = self._job(wanted, needed), self.size(wanted, needed)
        verdict = admits(
            self.supply.resources, demand, present=self.supply.present, needs=job.needs, running=self.taken,
            what=job.producer,
        )  # fmt: skip
        self.admitted[wanted.key] = (job, verdict)
        if verdict:
            return self._behind(wanted, demand)
        if self.box is None:
            if self.serve.hpc and wanted.kind != REQUEST:
                self.parts_waiting = self.parts_waiting or wanted.key  # parts keep the seat ahead of requests
            if 'cpu' in verdict.lacking and self.cores_held:
                return f'{NOT_ADMITTED}: {verdict.why}; {self.cores_held}; {CORES_DOOR}'
            if 'files' not in verdict.lacking:
                return f'{NOT_ADMITTED}: {verdict.why}'
            self._held = self.files_held() if self._held is None else self._held
            return f'{NOT_ADMITTED}: {verdict.why}' + (f'; {self._held}' if self._held else '')
        seen = self.box.outlook(demand)
        if seen.over:
            self.over[wanted.key] = (wanted, demand, seen)
        elif not math.isinf(seen.start):
            self.ahead.append((wanted.key, demand))
        door = f'; {RESEARCH_SEAT_DOOR}' if seen.over or 'mem_gb' in verdict.lacking else ''
        return f'{NOT_ADMITTED}: {verdict.why}; {seen.text(self.box.now)}{door}'

    def _wall_s(self, wanted: Candidate) -> int:
        """How long *wanted*'s box claim holds: a request's declared wall, else a part's day."""
        return round(self._declared(wanted).wall) if wanted.kind == REQUEST else BOX_WALL_S

    def _behind(self, wanted: Candidate, demand: Mapping[str, float]) -> str:
        """Why *wanted*, admitted, still waits: claiming it would delay a higher-ranked part's start (``''``: never)."""
        if self.box is None or not self.ahead:
            return ''
        wall_s = self._wall_s(wanted)
        for key, ahead in self.ahead:
            if self.box.delays(ahead, demand, wall_s):
                return f'{NOT_ADMITTED}: queued behind {key}, which ranks first: claiming this would delay its start'
        return ''

    def _took(self, wanted: Candidate, needed: frozenset[str]) -> None:
        """Count *wanted*'s claim as running at its demand -- in the box's view too, until its wall."""
        demand = self.size(wanted, needed)
        self.taken.append(Resources(demand))
        if self.box is not None:
            self.box.hold(demand, self._wall_s(wanted))

    def _take(self, one: Work, wanted: Candidate, needed: frozenset[str]) -> tuple[Work, str]:
        if one.cluster is not None and one.cluster.outputs and self.store_why:
            why = f'its declared outputs could exceed threshold and {self.store_why}'
            self.refused.append(f'{one.context}: not claimed -- {why}')
            return one, why
        one = dataclasses.replace(one, demand=self.size(wanted, needed))
        if self.reserve is not None and one.cluster is None:
            held = self.reserve(one)  # the box's one ledger decides BEFORE anything is posted on the part
            if isinstance(held, str):
                return one, f'{NOT_ADMITTED}: the box ledger refused it -- {held}'
            one = dataclasses.replace(one, box=held)
        try:
            one = claim(self.client, one, self.me)
        except BaseException:
            if one.box:
                release(BoxClaim(one.box, 0.0))
            raise
        if one.state == MINE:
            self.claimed.append(one)
            self._took(wanted, needed)
            if self.serve.hpc:
                self.seat_runs[one.sha] = one.context
                self.request_cores += self._declared(wanted).cpu if wanted.kind == REQUEST else 0.0
        elif one.box:
            release(BoxClaim(one.box, 0.0))  # another host holds the part: its box claim is not ours to keep
        return one, ''


def seat_runs(declared: Declared, *, runs_tests: bool, pinned_here: bool = False) -> bool:
    """Whether a cluster seat runs the request producing *declared*.

    Over a linux need-set only: :data:`TESTS` on a seat the roles binding names as the repo's ``tests`` executor
    (*runs_tests*, :func:`dev_lab.dev.roles.performs_on`), and :data:`CASE` on a research seat the request is pinned
    to (*pinned_here*, PROPOSED D9).
    """
    producer = (runs_tests and declared.name == TESTS) or (pinned_here and declared.name == CASE)
    return producer and _linux(declared.needs)


def _linux(needs: frozenset[str]) -> bool:
    """Whether *needs* names no OS but linux: what a cluster seat can satisfy."""
    return not (needs & (set(OS_NAMES.values()) - {OS_NAMES['linux']}))


# ORIGINAL: split out of forgetick/forgeserve inside the kit; no consumer held them.
__provenance__ = ('original',)

"""SERVE'S ROUNDS -- claim while producing: admit, claim, start, wait; again while a local producer lives.

Extracted from :mod:`dev_lab.dev.forgeserve` (its module docstring states the sequence). A round reads
what this host admits against NOW (:func:`supply_now`: a cluster's standing, else what the box ledger can
still admit -- every producer this serve started and every interactive run is a claim on it already), runs
:func:`dev_lab.dev.forgetick.tick` with each cluster run in flight as running demand, and starts a producer
thread for each local part it claimed (:class:`Producing`,
each one :func:`dev_lab.dev.forgeproduce.produce`). The next round comes one tick period later or when a
producer ends; none comes after a producer was STOPPED on purpose (:mod:`dev_lab.dev.stoprun`). Every
producer thread is joined before the rounds return or raise.

THE HOST CARD IS PUBLISHED AFTER EVERY ROUND, and a serve asked to stop (SIGTERM: the tick at its wall, or
``tick-stop``) raises a ``wall`` alarm naming its phase and publishes the card carrying it before it lets go
(:meth:`Rounds.walled`), within :data:`WALL_CARD_S`. Measured 2026-12-04 (Ada): the card was published only after
the rounds, a point a tick killed at its wall never reached -- its tick time froze, ``forge queue`` read the host
dead, and no alarm surfaced for 11 h.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import sys
import threading
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.box import Capacity, Holding, Refused, take
from lab_commons.box.ledger import Read
from lab_commons.box.providers import box_engine
from lab_commons.box.supply import Reading
from lab_commons.compute.model import Demand, Supply
from lab_commons.compute.presence import cached
from lab_commons.hpc.account import ClusterAccount

from dev_lab.dev import forgerun, forgerunstate, gpuneeds, tickholder
from dev_lab.dev._forgeproduce_box import box_claim
from dev_lab.dev.forgealarm import AUTH, WALL, Alarm
from dev_lab.dev.forgeclaim import Work
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefleet import watch as fleet_watch
from dev_lab.dev.forgehosts import HostCard, card_host, publish_card
from dev_lab.dev.forgeproduce import Produced
from dev_lab.dev.forgetick import TickReport, tick
from dev_lab.dev.forgewait import Box
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.tickholder import phase

__all__ = [
    'UNSUBMITTED_STALE_S',
    'WALL_CARD_S',
    'Charges',
    'Producing',
    'Rounds',
    'box_now',
    'locked_fetch',
    'reserve',
    'run_born',
    'supply_now',
    'unsubmitted_charges',
]

#: How long a serve asked to stop may spend on its wall alarm and card, in seconds: well inside the grace the tick
#: gives it before it is killed (:data:`dev_lab.dev.hpcaccount.tickwall.GRACE_S`).
WALL_CARD_S: Final = 30.0


def locked_fetch(fetch: Callable[[Path], None]) -> Callable[[Path], None]:
    """*fetch*, one call at a time: two fetches into one repository race on its refs."""
    lock = threading.Lock()

    def fetched(here: Path) -> None:
        with lock:
            fetch(here)

    return fetched


#: How long a run may sit claimed or submitting before admission stops charging it, in seconds: a build window. A run
#: stuck past it (a fault: :func:`dev_lab.dev.forgerun.advance` keeps it unchanged while its submit returns nothing)
#: was re-charged every round forever.
UNSUBMITTED_STALE_S: Final = 2 * 3600.0


@dataclass(frozen=True)
class Charges:
    """What the unsubmitted cluster runs hold against admission, who holds it, and which runs are past the window."""

    running: tuple[Demand, ...]
    held: str
    stale: tuple[str, ...]


def run_born(run: forgerunstate.Run) -> float:
    """When *run*'s file was last written, on this host's clock: the start of its claimed/submitting window."""
    return (forgerunstate.directory() / f'{forgerunstate.name_of(run)}.json').stat().st_mtime


def unsubmitted_charges(
    runs: Sequence[forgerunstate.Run],
    sized: Callable[[frozenset[str]], Demand],
    *,
    tree: Callable[[forgerunstate.Run], Path | None],
    born: Callable[[forgerunstate.Run], float],
    now: float,
) -> Charges:
    """Each CLAIMED/SUBMITTING run's charge: its sized demand, less ``files`` once its tree exists on disk.

    A submitted run's tasks are in the cluster's standing already; an unsubmitted one's tree, once created, is in the
    quota reading already -- charging its files again was a double count. A run past :data:`UNSUBMITTED_STALE_S` is
    not charged at all and is named in :attr:`Charges.stale`.
    """
    unsubmitted = (forgerunstate.CLAIMED_PHASE, forgerunstate.SUBMITTING)
    running: list[Demand] = []
    holders: list[str] = []
    stale: list[str] = []
    for run in runs:
        if run.phase not in unsubmitted:
            continue
        name = f'{run.sha[:12]}:{run.platform}'
        try:
            age = now - born(run)
        except OSError:
            age = 0.0  # no file yet: fresh
        if age > UNSUBMITTED_STALE_S:
            stale.append(name)
            continue
        demand = sized(needs_of_row(run.platform))
        where = tree(run)
        if where is not None and where.exists():
            demand = Demand({key: amount for key, amount in demand.items() if key != 'files'})
        running.append(demand)
        holders.append(name)
    held = f'held by {len(holders)} unsubmitted runs: {" ".join(holders)}' if holders else ''
    return Charges(tuple(running), held, tuple(stale))


@dataclass
class Rounds:
    """Serve's ROUNDS (the module docstring): admit and claim, start what was claimed, wait; while a producer lives.

    *ticking* and *carding* are the keywords every :func:`~dev_lab.dev.forgetick.tick` and every host card
    share; *supplied* is :func:`supply_now` with its host bound, *holding* the box ledger's claims now (none on a
    cluster); *runs* the cluster runs here, each NOT YET SUBMITTED one running at *sized* of its need-set -- a
    submitted one's tasks are already held in the cluster's standing, and counting them twice starved the queue.
    *room* is this box as a round's pass sees it (:func:`box_now`; ``None`` on a cluster), *cards* every host card.
    """

    root: Path
    repo: str
    alarm: Callable[[Alarm], object]
    runs: list[forgerunstate.Run]
    slurm: forgerunstate.Cluster | None
    say: Callable[[str], None]
    sized: Callable[[frozenset[str]], Demand]
    supplied: Callable[[Sequence[Holding]], Supply]
    holding: Callable[[], Sequence[Holding]]
    ticking: Mapping[str, Any]
    carding: Mapping[str, Any]
    produce: Callable[..., Produced]
    latest: dict[str, Any] = dataclasses.field(default_factory=dict[str, Any])  # the last round: what the card shows
    room: Callable[[Sequence[Holding]], Box | None] = lambda _held: None
    cards: Sequence[HostCard] = ()
    claimed: list[Work] = dataclasses.field(default_factory=list[Work])  # every round's claims: what each card names

    def __post_init__(self) -> None:
        """The producers, publishing this host's card at every beat."""
        self.producing = Producing(self.produce, card=self.card)
        self._walled = False

    def serve(self, beat_s: float) -> tuple[list[TickReport], list[Produced]]:
        """A round, then one per *beat_s* or per producer that ended, until none lives or one was stopped.

        Every producer is joined before this returns or raises. A platform none of *cards* serves alarms first
        (:func:`dev_lab.dev.forgefleet.watch`). Asked to stop, it publishes its wall card first (:meth:`walled`).
        """
        fleet_watch(self.cards, datetime.now(UTC), alarm=self.alarm, repo=self.repo)  # a platform with no live host
        rounds: list[TickReport] = []
        try:
            with self.walling():  # the wall card goes out before the producers are joined
                rounds.append(self.one(1))
                while self.producing.wait(beat_s) and not self.producing.stopped():
                    rounds.append(self.one(len(rounds) + 1))
        finally:
            phase('waiting on producers')
            produced = self.producing.join()
        return rounds, produced

    def one(self, number: int = 1) -> TickReport:
        """Round *number*: what this host admits against now, the tick, a start for everything it claimed, its card."""
        phase(f'round {number}: claiming')
        held = tuple(self.holding())
        supply = self.supplied(held)
        # a run Slurm holds is in the standing already (every pending and running task): only an unsubmitted one is not
        charges = unsubmitted_charges(
            self.runs, self.sized, tree=self._tree, born=run_born, now=time.time()
        )  # fmt: skip
        for stale in charges.stale:
            self.say(f'{stale}: unsubmitted past {UNSUBMITTED_STALE_S / 3600:g} h, no longer charged against admission')
        box = self.room(held)
        ticked = _tick(
            self.repo, self.root, self.alarm, **self.ticking,
            supply=supply, running=charges.running, unsubmitted_held=charges.held, box=box, cards=self.cards,
            say=self.say,
        )  # fmt: skip
        self.latest.update(ticked=ticked, supply=supply, held=held, box=box)
        local = [item for item in ticked.claimed if item.cluster is None or item.holder is None]
        self.runs += [forgerun.start(item, item.holder) for item in ticked.claimed if item not in local and item.holder]
        for item in local:
            self.producing.start(item)
        self.claimed += ticked.claimed
        self.card(self.claimed)  # ONE upsert per round: a tick ended at its wall still leaves a fresh card
        if self.producing.live():
            phase(f'round {number}: producing {self.producing.live()} part(s)')
        return ticked

    def _tree(self, run: forgerunstate.Run) -> Path | None:
        return None if self.slurm is None else self.slurm.tree(run)

    @contextlib.contextmanager
    def walling(self) -> Generator[None]:
        """The block, publishing the wall card (:meth:`walled`) when SIGTERM ends it (forgeservesteps._terminated)."""
        try:
            yield
        except SystemExit:
            self.walled()
            raise

    def walled(self) -> None:
        """Asked to stop: raise the ``wall`` alarm naming the phase, and publish the card carrying it; once.

        Bounded by :data:`WALL_CARD_S` (a forge that hangs is said, never waited past the tick's grace). The phase is
        the tick's holder record's (:mod:`dev_lab.dev.tickholder`); past its wall the stop is the wall's, else
        ``tick-stop``'s.
        """
        if self._walled:
            return
        self._walled = True
        holder = tickholder.running()
        doing = holder.phase if holder else 'an unrecorded phase'
        why = 'ended at its wall' if holder and tickholder.age(holder) >= holder.wall_s else 'stopped'
        body = 'the next tick resumes every run from its last saved step; a wall every tick needs a longer tick_wall'

        def publish() -> None:
            self.alarm(Alarm(WALL, self.repo, f'tick {why} in phase {doing}', body, about=doing))
            self.card(self.claimed)

        thread = threading.Thread(target=publish, name='wall-card', daemon=True)
        thread.start()
        thread.join(WALL_CARD_S)
        if thread.is_alive():
            self.say(f'[serve] the wall card was not published within {WALL_CARD_S:.0f} s; the serve lets go anyway')

    def opening(self, phase: str) -> None:
        """Publish this host's card as SERVING, in *phase*, before any round: what it holds, no queue read yet.

        Measured 2026-12-03 (Ada): a serve ran its 40-min wall inside its tick and published no card, so the queue
        read every Ada card stale while it served. The card carries the serve as ``held`` (pid, since, phase, seen
        now), the shape a cron tick that finds the lock held publishes (:func:`~dev_lab.dev.forgehosts.mark_held`).
        """
        now = datetime.now(UTC).isoformat()
        publish_card(
            self.root, (), (), **self.carding,
            running=tuple(f'{run.sha[:12]} {run.platform}' for run in self.runs if forgerunstate.held(run)),
            held={'pid': os.getpid(), 'since': now, 'phase': phase, 'seen': now},
        )  # fmt: skip

    def card(self, claimed: Sequence[Work], progress: Mapping[tuple[str, str], str] | None = None) -> None:
        """Publish this host's card: *claimed* with their *progress*, and the last round's queue and supply.

        ``running`` names the cluster runs the run store STILL holds: one settled or released while this tick
        advanced it has dropped its file and is not running (measured 2026-11-22: four runs settled "no job of
        this part was ever submitted; superseded by ..." were published as running by the tick that settled them).
        """
        ticked = self.latest.get('ticked')  # none yet: a serve stopped inside its first round
        publish_card(
            self.root, ticked.queue if ticked else (), claimed, **self.carding,
            artifacts=ticked.artifacts if ticked else '', supply=self.latest.get('supply'), progress=progress,
            size=self.latest['box'].size() if self.latest.get('box') else {},
            running=(*(f'{run.sha[:12]} {run.platform}' for run in self.runs if forgerunstate.held(run)),
                     *(f'{one.what} (pid {one.pid})' for one in self.latest.get('held', ()))),
        )  # fmt: skip


def supply_now(
    held: Sequence[Holding],
    *,
    name: str,
    standing: forgerunstate.Standing | None,
    capacity: Callable[[], Capacity] = Capacity.read,
    read: Read = Reading.now,
) -> Supply:
    """What this round admits against: the cluster standing, else what lies outside the box ledger's claims.

    The box's providers read the ledger themselves (:func:`lab_commons.box.providers.box_engine`), so *held* -- the
    round's own read of it -- is not read twice. The box also lists :data:`dev_lab.dev.gpuneeds.NEEDS` when its
    probed GPU qualifies.
    """
    del held
    if standing is not None:
        return dataclasses.replace(standing.supply, scope=name)
    size = capacity()
    available = box_engine(capacity=size, read=read, presence=cached()).available('box')
    listed = available.present | gpuneeds.present(size)  # learn by the probed GPU (dev_lab.dev.gpuneeds)
    return dataclasses.replace(available, scope=name, listed=listed)


def box_now(
    held: Sequence[Holding],
    *,
    capacity: Callable[[], Capacity] = Capacity.read,
    read: Read = Reading.now,
    clock: Callable[[], float] = time.time,
) -> Box:
    """The box as a round's claim pass sees it: its size, the ledger's claims *held*, the OS, the clock."""
    return Box(capacity(), list(held), read, clock())


def reserve(
    item: Work, *, root: Path, capacity: Callable[[], Capacity] = Capacity.read, read: Read = Reading.now
) -> int | str:
    """TAKE *item*'s box claim now, at exactly what its producer declares: its ledger row.

    The demand is :func:`~dev_lab.dev._forgeproduce_box.box_claim`'s. The tick calls this before it claims the
    part and the producer's box run adopts the row, so the one admission is the tick's. A box with no room
    returns why (nothing held, nothing to post).
    """
    size = capacity()
    try:
        held = take(box_claim(item, size, root=root), item.wall_s, f'{item.context}@{item.sha[:12]}', key=item.context,
                    capacity=size, read=read)  # fmt: skip
    except Refused as refused:
        return str(refused)
    return held.id


def _tick(repo: str, root: Path, alarm: Callable[[Alarm], object], **kwargs: object) -> TickReport:
    """One :func:`~dev_lab.dev.forgetick.tick`; the forge refusing the stored credential alarms before it raises."""
    try:
        return tick(root, **cast('dict[str, Any]', kwargs))
    except ForgeCallFailed as failed:
        if failed.credential_refused:
            seat = kwargs.get('seat')
            host = card_host(str(kwargs.get('machine') or ''), seat if isinstance(seat, ClusterAccount) else None)
            alarm(Alarm(AUTH, repo, f'the forge refused the stored credential on {host}', str(failed)))
        raise


class Producing:
    """The local producers this serve runs, one thread each (the module docstring): started, measured, joined.

    *produce* is :func:`dev_lab.dev.forgeproduce.produce` with everything but the part bound; each call
    is given its own *beat* (publishing the card with EVERY live part's progress). Results are kept in start
    order.
    """

    def __init__(self, produce: Callable[..., Produced], *, card: Callable[..., None]) -> None:
        """Nothing started yet; *card* publishes the host card with every live part."""
        self._produce, self._card = produce, card
        self._lock = threading.Condition()
        self._threads: list[threading.Thread] = []
        self._order: list[Work] = []
        self._live: dict[tuple[str, str], Work] = {}
        self._progress: dict[tuple[str, str], str] = {}
        self._done: dict[tuple[str, str], Produced] = {}
        self._failed: list[BaseException] = []

    def start(self, item: Work) -> None:
        """Produce *item* in a thread of its own."""
        with self._lock:
            self._order.append(item)
            self._live[item.sha, item.platform] = item
        thread = threading.Thread(target=self._one, args=(item,), name=f'produce-{item.platform}-{item.sha[:12]}')
        self._threads.append(thread)
        thread.start()

    def _one(self, item: Work) -> None:
        key = (item.sha, item.platform)

        def beat(elapsed: timedelta) -> None:
            with self._lock:  # one publisher at a time, and the card names every live part
                self._progress[key] = f'producing {elapsed.total_seconds() // 60:.0f}m'
                self._card(list(self._live.values()), progress=dict(self._progress))

        produced: Produced | None = None
        try:
            produced = self._produce(item, beat=beat)
        finally:  # a producer that raised hands its exception to join, which raises it in serve's own thread
            with self._lock:
                if produced is None:
                    self._failed.append(sys.exception() or RuntimeError(f'the producer of {key} ended without a part'))
                else:
                    self._done[key] = produced
                self._live.pop(key, None)
                self._progress.pop(key, None)
                self._lock.notify_all()

    def live(self) -> int:
        """How many producers still run."""
        with self._lock:
            return len(self._live)

    def stopped(self) -> bool:
        """Whether a producer was stopped on purpose (:mod:`dev_lab.dev.stoprun`)."""
        with self._lock:
            return any(one.stopped for one in self._done.values())

    def wait(self, timeout_s: float) -> bool:
        """Wait until a producer ends or *timeout_s* passes; whether to go on claiming (one lives, none raised)."""
        with self._lock:
            ended = len(self._done) + len(self._failed)
            self._lock.wait_for(lambda: len(self._done) + len(self._failed) > ended or not self._live, timeout_s)
            return bool(self._live) and not self._failed

    def join(self) -> list[Produced]:
        """Wait for every producer; what each produced, in start order. A producer that raised raises here."""
        for thread in self._threads:
            thread.join()
        if self._failed:
            raise self._failed[0]
        return [self._done[item.sha, item.platform] for item in self._order]


__provenance__ = ('original',)

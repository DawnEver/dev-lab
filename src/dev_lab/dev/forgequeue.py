"""THE STATUS COMMAND -- ``python -m dev_lab.dev.forge queue``: the work queue, runs in flight, hosts, starvation.

Read-only, and read from the forge, so any machine with a forge credential sees what a cluster login
node sees: every waiting candidate with its class, value, expected cost, score, wait and what blocks it
(:mod:`dev_lab.dev.forgeschedule`); every run in flight with its owner and the live progress its
claim carries (:class:`dev_lab.dev.forgeclaim.Claim`); every host card, stale ones flagged
(:mod:`dev_lab.dev.forgehosts`) with its supply and what runs on it; and every candidate starved
past its class's bound. A candidate EVERY live host serving it refuses to admit says so, naming each host and the
resources it lacks there (``no host admits it -- box-g lacking cpu; ada/alice lacking mem_gb``). It first brings
up to origin ONLY the refs it ranks (:func:`served_fetch`: the integration branch, the trunk, every
``pr/*/integration``, the declared trains and ``classes_by_ref`` branches -- never all ~700 heads, 25-31 s measured on
v1), and posts nothing.

It also lists every undeclared origin branch idle past its grace (:mod:`dev_lab.dev.branchprune`):
``deletable`` (merged, the repo has not opted into pruning), ``delete`` (any serving host prunes it on
its next tick) or ``stale`` (unmerged: alarmed, never deleted). Those rows read origin's other heads as last
fetched in full (``forge sync``, a prune tick): the queue never pays a whole-remote fetch for an advisory listing.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import functools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from lab_commons.box import Capacity
from lab_commons.compute.learned import learned
from lab_commons.compute.model import INTEGRATION, REQUEST, Candidate, Ranked, Schedule, expected_cost, rank
from lab_commons.compute.serves import Serves
from lab_commons.config import section
from lab_commons.hpc.declared import OutdatedKit
from lab_commons.log import emit

from dev_lab.dev import taskhead, taskindex
from dev_lab.dev.branchprune import listing
from dev_lab.dev.branchset import BranchSetNotDeclared
from dev_lab.dev.forge import NoCredential, Transport, UnreadableRemote, fetch_matching, forge_transport
from dev_lab.dev.forgecarry import docs_only, part_standing
from dev_lab.dev.forgeclaim import CLAIMED, DONE, Claim, assess, forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecoalesce import behind, prefetch_tips, tips_held
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed, within
from dev_lab.dev.forgehosts import HostCard, read_cards, serving_cards
from dev_lab.dev.forgephases import FETCH, Phases
from dev_lab.dev.forgeprovides import supplied, unserved
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.forgequeueshow import render
from dev_lab.dev.forgerequest import Declared, UndeclaredRequest, declared_request
from dev_lab.dev.forgescarce import prefetch as prefetch_scarce
from dev_lab.dev.forgescarce import unreached
from dev_lab.dev.forgeschedule import (
    NO_HOST,
    NOT_ADMITTED,
    candidates,
    host_weights,
    load_schedule,
    repo_name,
    starving,
    train_refs,
)
from dev_lab.dev.forgesettled import SettledHistories
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.platformparts import derived, origin_url, part_context
from dev_lab.dev.unproduced import unproduced_waived
from dev_lab.dev.vocabularies import declared

#: The queue's whole forge read, seconds: past it the queue names the call it waited on (NETWORK-RETRY-THEN-REPORT).
QUEUE_BUDGET_S = 90.0
#: The per-candidate local git judgment's own bound, seconds: never the verb's FORGE-VERB-DEADLINE (v1 2026-12-03).
JUDGE_BUDGET_S = 120.0
#: What a row says whose judgment did not finish within :data:`JUDGE_BUDGET_S` -- always followed by its cause and door.
NOT_JUDGED = 'not judged'
#: The doors a row :data:`NOT_JUDGED` names: a fresher clone answers faster, a longer budget waits longer.
_JUDGE_DOOR = 'door: python -m dev_lab.dev.netverb -- fetch --prune origin, or rerun with a longer budget (--judge-s N)'

__all__ = [
    'JUDGE_BUDGET_S',
    'NOT_JUDGED',
    'QUEUE_BUDGET_S',
    'forge_queue',
    'main',
    'served_fetch',
    'served_patterns',
    'unadmitted',
    'view',
]


def _row(item: Ranked, favored: Sequence[str] = ()) -> dict[str, Any]:
    return {
        'priority': list(favored),
        'candidate': item.candidate.key,
        'class': item.candidate.kind,
        'value': round(item.value, 2),
        'cost_h': round(item.cost_h, 3),
        'score': round(item.score, 3),
        'wait_h': round(item.wait_h, 2),
        'blocked': item.blocked,
    }


def served_patterns(root: Path) -> list[str]:
    """The branch globs whose tips the queue ranks (:func:`dev_lab.dev.forgeschedule.landing`, plus the trunk)."""
    policy = load_policy(root)
    globs = [policy.integration, policy.trunk, *taskhead.GLOBS, *train_refs(root), *load_schedule(root).classes_by_ref]
    return list(dict.fromkeys(globs))


def served_fetch(root: Path, *, deadline: float | None = None) -> None:
    """Bring only the tips of :func:`served_patterns` up to origin (:func:`~dev_lab.dev.forge.fetch_matching`)."""
    fetch_matching(root, served_patterns(root), deadline=deadline)


def _quiet(_line: str) -> None:
    """Say nothing (a caller that wants no progress)."""


class _Progress:
    """Each phase of one queue read said as it starts (``[queue] judge ...``) and ends, with counts and seconds."""

    def __init__(self, say: Callable[[str], None] = _quiet, clock: Callable[[], float] = time.monotonic) -> None:
        """Say through *say*, time on *clock*."""
        self.say, self.clock, self.began = say, clock, {}

    def start(self, phase: str) -> None:
        """Say *phase* starts."""
        self.began[phase] = self.clock()
        self.say(f'[queue] {phase} ...')

    def done(self, phase: str, counts: str) -> None:
        """Say *phase* ended, with *counts* and its seconds."""
        self.say(f'[queue] {phase} done: {counts} ({self.clock() - self.began.get(phase, self.clock()):.1f} s)')


def view(
    root: Path,
    client: Client,
    *,
    fetch: Callable[[Path], None] = served_fetch,
    judge_s: float = JUDGE_BUDGET_S,
    say: Callable[[str], None] = _quiet,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """The whole picture as data: ``queue``, ``in_flight``, ``hosts``, ``starved`` (module docstring).

    *say* hears each phase as it starts (``[queue] judge ...``) and ends, with its count and seconds on *clock*: a
    long read is never a silent one (v1 2026-12-05, 482 s with nothing printed).
    """
    schedule = load_schedule(root)  # the declared config refuses before any network call
    progress = _Progress(say, clock)
    progress.start('fetch')
    fetch(root)
    progress.done('fetch', 'origin')
    progress.start('hosts')
    now = forge_now(client)
    cards, unbound = serving_cards(root, read_cards(client))
    progress.done('hosts', f'{len(cards)} card(s)')
    ranked, in_flight = forge_queue(root, client, cards, now=now, schedule=schedule, judge_s=judge_s,
                                    progress=progress)  # fmt: skip
    progress.start('compute')
    live = [card for card in cards if not card.stale(now)]

    def row(item: Ranked) -> dict[str, Any]:
        return _row(item, [card.host for card in live if card.favors(item.candidate)])

    try:
        branches = [dataclasses.asdict(row) for row in listing(root, client, now=now)]
    except BranchSetNotDeclared as undeclared:  # the queue still reads; the branch rows say why they are absent
        branches = [{'action': 'unread', 'ref': '-', 'sha': '', 'rule': str(undeclared), 'idle_h': 0.0}]
    progress.done('compute', f'{len(ranked)} row(s), {len(branches)} branch(es)')
    return {
        'now': now.isoformat(),
        'queue': [row(item) for item in ranked],
        'branches': branches,
        'in_flight': in_flight,
        'hosts': [
            {
                **dataclasses.asdict(card),
                'holds': list(card.holds),
                'alarms': list(card.alarms),
                'running': list(card.running),
                'stale': card.stale(now),
            }
            for card in cards
        ],
        'starved': [row(item) for _, item in starving(ranked, schedule)],
        'unbound': [card.host for card in unbound],
    }


def forge_queue(
    root: Path,
    client: Client,
    cards: Sequence[HostCard],
    *,
    now: datetime,
    schedule: Schedule,
    judge_s: float = JUDGE_BUDGET_S,
    clock: Callable[[], float] = time.monotonic,
    progress: _Progress | None = None,
) -> tuple[list[Ranked], list[dict[str, Any]]]:
    """The queue ACROSS hosts, ranked, each waiting candidate blocked by what every live card says; and in flight.

    Fetches nothing: the caller holds origin as fresh as it needs. The per-candidate judgment (a declaration, a
    docs-only carry, a coalesced run behind it) is local git work bounded by *judge_s* on *clock*: a row it could not
    judge in time -- the budget spent, or one git read timed out -- says :data:`NOT_JUDGED` with that cause and its
    door, and the read goes on. Every row's first-parent history is read up front in a few batched git processes
    (:func:`~dev_lab.dev.forgecoalesce.prefetch_tips`), never one per row. *progress* hears the listing and judge.
    """
    progress = progress or _Progress(clock=clock)
    repo = repo_name(client)
    history = SettledHistories(client)  # one read per sha, none once settled (dev_lab.dev.forgesettled)

    policy = load_policy(root)
    declare = _declared_once()
    until = clock() + judge_s  # ONE local git budget: the listing's per-ref reads, then each row's judgment

    def prefetch(shas: Iterable[str]) -> None:
        """Every served sha's statuses, and its declaration and fork in one git walk each (never one per sha)."""
        shas = list(shas)
        history.prefetch(shas)
        prefetch_scarce(root, policy.integration, shas)

    progress.start('listing')
    found = candidates(
        root, client, repo=repo, parts=lambda sha: derived(history(sha)), schedule=schedule, policy=policy, now=now,
        waived=lambda sha: unreached(root, client, policy.integration, sha, history(sha))
        | unproduced_waived(root, sha, history(sha)),
        prefetch=prefetch,
        declare=declare,
        judging=lambda: clock() < until,
        history=history.fresh,
        prefetch_ages=history.prefetch_fresh,
    )  # fmt: skip
    waiting, in_flight = _standing(found, history, now)
    progress.done('listing', f'{len(found)} candidate(s), {len(waiting)} waiting, {len(in_flight)} in flight')
    cost = expected_cost(learned(origin_url(root)), schedule.prior_cost_h)
    read: dict[str, str] = {}

    def refused(one: Candidate) -> str:
        """Why *one* cannot be produced as its sha declares it: a request's producer, a part's vocabulary."""
        if one.kind == REQUEST:
            return _refused(lambda: declare(root, one.sha, one.producer, one.paths) and '')
        if one.sha not in read:
            read[one.sha] = _refused(lambda: declared(root, one.sha)[1] if one.sha else '')
        return read[one.sha]

    def carried_hold(one: Candidate) -> str:
        """Why *one* is never claimed: its part carries from a docs-only ancestor (DOCS-ONLY-CARRIES)."""
        if one.kind == REQUEST:
            return ''
        carry = docs_only(
            root, one.sha, part_standing(history, part_context(one.platform), now), prefetch=history.prefetch
        )
        return carry.hold if carry is not None else ''

    weights = host_weights(section('schedule'))
    spent = f'{NOT_JUDGED}: the local git budget ran out after {judge_s:g} s ({len(waiting)} refs); {_JUDGE_DOOR}'

    def judged(one: Candidate) -> str:
        """Why *one* waits, read from local git within the judgment budget; past it, :data:`NOT_JUDGED` and why."""
        if clock() >= until:
            return spent
        try:
            return (
                refused(one) or carried_hold(one) or behind(root, one, schedule, history, now) or _why(one, cards, now)
            )
        except subprocess.TimeoutExpired as late:
            return _timed_out(late)

    order = rank(waiting, {repo: schedule}, now, cost_h={repo: cost}, weights=weights)
    progress.start('judge')
    with tips_held():  # a sha has one row per part: its first-parent history is read once for all of them
        _prefetch_within(root, _tip_asks(waiting, schedule, policy.integration), until - clock())
        ranked = [dataclasses.replace(item, blocked=judged(item.candidate)) for item in order]
    unjudged = sum(item.blocked.startswith(NOT_JUDGED) for item in ranked)
    progress.done('judge', f'{len(ranked)} row(s), {unjudged} not judged')
    return ranked, in_flight


def _timed_out(late: subprocess.TimeoutExpired) -> str:
    """What a row says whose git read *late* timed out: :data:`NOT_JUDGED`, the call, and the door."""
    cmd = late.cmd if isinstance(late.cmd, str) else ' '.join(str(arg) for arg in late.cmd[:2])
    return f'{NOT_JUDGED}: a local git read timed out ({cmd}, {late.timeout:g} s); {_JUDGE_DOOR}'


def _prefetch_within(root: Path, asks: set[tuple[str, str]], left: float) -> None:
    """Every ask's history in a few batched gits, within *left* seconds; past it each row's own read names it."""
    if left > 0:
        with contextlib.suppress(subprocess.TimeoutExpired):
            prefetch_tips(root, asks, timeout=left)


def _tip_asks(waiting: Iterable[Candidate], schedule: Schedule, integration: str) -> set[tuple[str, str]]:
    """Every ``(tip, since)`` the judgment asks :func:`~dev_lab.dev.forgecoalesce.earlier_tips` (carry and behind)."""
    asks = set()
    for one in waiting:
        if one.kind == REQUEST or not one.sha:
            continue
        asks.add((one.sha, ''))
        if one.kind in schedule.coalesce and one.kind != INTEGRATION:
            asks.add((one.sha, f'refs/remotes/origin/{integration}'))
    return asks


def _declared_once() -> Callable[..., Declared]:
    """:func:`declared_request`, answering each ``(sha, producer, paths)`` ONCE for this read -- its refusal too.

    The listing (:func:`~dev_lab.dev.forgeschedule.candidates`) and the refusal (:func:`forge_queue`) both ask of
    every request; each answer reads git and the learned table, and asked twice it cost ``forge queue`` ~21 s
    of a 91 s read (2026-11-18). Held for ONE read only: the learned price it carries moves between reads. The box's
    size is read ONCE for the read too: per request it probed the GPUs 72 times (19 s, 2026-12-03).
    """
    held: dict[tuple[str, str, tuple[str, ...]], Declared | UndeclaredRequest | OutdatedKit] = {}
    capacity = functools.cache(Capacity.read)

    def declare(root: Path, sha: str, producer: str, paths: Sequence[str] = ()) -> Declared:
        key = (sha, producer, tuple(paths))
        if key not in held:
            try:
                held[key] = declared_request(root, sha, producer, paths, capacity=capacity)
            except (UndeclaredRequest, OutdatedKit) as why:
                held[key] = why
        answer = held[key]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return declare


def unadmitted(blocked: str) -> bool:
    """Whether *blocked*, a reason read across every live card, says NO host can take it (not one host's wait)."""
    return blocked.startswith(NO_HOST)


def _refused(read: Callable[[], str]) -> str:
    """What *read* says refuses a declaration; a reader older than the sha says so, and the sha waits.

    A commit this clone has not fetched (a PR head the serve clone never pulled) waits naming the git call that could
    not read it -- never raised: one unreadable head must not cost the whole queue read (Ada 2026-12-02).
    """
    try:
        return read()
    except (UndeclaredRequest, OutdatedKit) as why:
        return str(why)
    except subprocess.CalledProcessError as unread:
        return f'its commit is not in this clone ({unread}) -- it waits for a fetch'


def _standing(
    found: Sequence[Candidate], history: Callable[[str], Sequence[CommitStatus]], now: datetime
) -> tuple[list[Candidate], list[dict[str, Any]]]:
    """``(waiting, in flight)``: a part and a request are one job, each assessed in its own context."""
    nobody = Claim('', '', now)
    waiting: list[Candidate] = []
    in_flight: list[dict[str, Any]] = []
    for one in found:
        context = one.ref if one.kind == REQUEST else part_context(one.platform)
        state, holder = assess(history(one.sha), context, me=nobody, now=now, newest=True)  # a candidate is a tip
        if state == DONE:
            continue
        if state == CLAIMED and holder is not None:
            owner = holder.hpc or holder.machine or '-'
            in_flight.append(
                {'candidate': one.key, 'sha': one.sha, 'owner': owner, 'login': holder.login}
                | {'progress': holder.progress}
                | {'until': holder.until.isoformat()}
            )
            continue
        waiting.append(one)
    return waiting, in_flight


def _why(candidate: Candidate, cards: Sequence[HostCard], now: datetime) -> str:
    try:
        needed = needs_of_row(candidate.platform)  # a row (``base@windows``) needs what its part needs
    except ValueError as why:
        return str(why)
    unclaimable = unserved(needed, [supplied(card, now) for card in cards])
    if unclaimable:
        return unclaimable
    serving = [card for card in cards if (has := supplied(card, now)) and needed <= has]  # a stale card has nothing
    skipping = [(card.host, Serves(card.serves, frozenset(card.withholds)).skips(needed)) for card in serving]
    if serving and all(why for _, why in skipping):
        return f'{NO_HOST} claims it -- ' + '; '.join(f'{host} {why}' for host, why in skipping)
    serving = [card for card in serving if not Serves(card.serves, frozenset(card.withholds)).skips(needed)]
    reasons = [(card.host, card.waiting[candidate.key]) for card in serving if candidate.key in card.waiting]
    refused = [(host, why) for host, why in reasons if why.startswith(f'{NOT_ADMITTED}: ')]
    if refused and len(refused) == len(serving):
        named = '; '.join(f'{host} {why.removeprefix(f"{NOT_ADMITTED}: ")}' for host, why in refused)
        return f'{NO_HOST} admits it -- {named}'
    return reasons[0][1] if reasons else ''


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] | None = None,
    budget_s: float = QUEUE_BUDGET_S,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """``queue [--json]``; exit 1 when the forge cannot be read, or not within *budget_s* -- naming the call.

    ``queue --render N`` instead regenerates issue N's one index comment from the task issues
    (:func:`~dev_lab.dev.taskindex.render_index`).

    ONE deadline, *budget_s* from the start, bounds the whole read: the fetch (every attempt and backoff,
    :func:`served_fetch`'s *deadline*) and then each forge call, cut to what the fetch
    left. A slow fetch therefore leaves the calls less, and a spent budget is named rather than waited out.
    *clock* is the monotonic clock the deadline and the phase timings read (a test injects one).
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge queue', description=(__doc__ or 'queue').splitlines()[0])
    parser.add_argument('--json', action='store_true', help='print the whole view as JSON')
    parser.add_argument(
        '--render', type=int, default=None, metavar='N',
        help="regenerate issue N's one index comment from the task issues and pending user decisions",
    )  # fmt: skip
    parser.add_argument(
        '--judge-s', type=float, default=JUDGE_BUDGET_S, metavar='N',
        help=f'the local git judgment budget, seconds (default {JUDGE_BUDGET_S:g}); a row past it says not judged',
    )  # fmt: skip
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    if args.render is not None:
        return _rendered(root, args.render, env, transport)
    phases = Phases(clock)
    try:
        deadline = clock() + budget_s
        bounded = within(phases.transport(transport), deadline, 'the queue', budget_s, now=clock)
        built = client_for(root, env=dict(os.environ) if env is None else env, transport=bounded)
        fetching = phases.timed(FETCH, fetch or functools.partial(served_fetch, deadline=deadline))
        with phases.children():
            seen = view(root, built, fetch=fetching, judge_s=args.judge_s, say=functools.partial(emit, err=True),
                        clock=clock)  # fmt: skip
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError, ValueError) as failed:
        emit(f'[queue] {failed}{_where_it_went(failed, phases)}', err=True)
        emit(f'[queue] {phases.line()}', err=True)
        return 1
    emit(json.dumps(seen, indent=2) if args.json else '\n'.join(render(seen)))
    emit(f'[queue] {phases.line()}', err=bool(args.json))
    return 0


def _rendered(root: Path, number: int, env: Mapping[str, str] | None, transport: Transport) -> int:
    try:
        client = client_for(root, env=env, transport=transport)
        said = taskindex.render_index(client, number, pending=taskindex.pending_decisions(), now=forge_now(client))
    except (ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:  # no credential/remote: OSError
        emit(f'[queue] {failed}', err=True)
        return 1
    emit(f'#{number} index {said}')
    return 0


def _where_it_went(failed: BaseException, phases: Phases) -> str:
    """For a spent read budget, the phase that spent most of it -- so "the forge is slow" is answered, not guessed."""
    spent = failed
    while spent is not None and not isinstance(spent, BudgetSpent):
        spent = spent.__cause__ or spent.__context__
    if spent is None and 'read budget' not in str(failed):
        return ''
    phase, seconds = phases.dominant()
    return f' -- most of it went to {phase} ({seconds:.1f} s)'


__provenance__ = ('original',)

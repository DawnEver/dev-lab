"""THE STATUS COMMAND -- ``python -m dev_lab.dev.forge queue``: the work queue, runs in flight, hosts, starvation.

Read-only, and read from the forge, so any machine with a forge credential sees what a cluster login
node sees: every waiting candidate with its class, value, expected cost, score, wait and what blocks it
(:mod:`dev_lab.dev.forgeschedule`); every run in flight with its owner and the live progress its
claim carries (:class:`dev_lab.dev.forgeclaim.Claim`); every host card, stale ones flagged
(:mod:`dev_lab.dev.forgehosts`) with its supply and what runs on it; and every candidate starved
past its class's bound. A candidate EVERY live host serving it refuses to admit says so, naming each host and the
resources it lacks there (``no host admits it -- box-g lacking cpu; ada/alice lacking mem_gb``). It fetches
``origin`` first so the refs it ranks are the forge's, and posts nothing.

It also lists every undeclared origin branch idle past its grace (:mod:`dev_lab.dev.branchprune`):
``deletable`` (merged, the repo has not opted into pruning), ``delete`` (any serving host prunes it on
its next tick) or ``stale`` (unmerged: alarmed, never deleted).
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from lab_commons.compute.learned import learned
from lab_commons.compute.model import REQUEST, Candidate, Ranked, Schedule, expected_cost, rank, starved
from lab_commons.compute.priority import Priority
from lab_commons.compute.serves import EVERY, Serves
from lab_commons.config import section
from lab_commons.hpc.declared import OutdatedKit
from lab_commons.hpc.needsets import declared_at
from lab_commons.log import emit

from dev_lab.dev import forgerunshow, issueclaim
from dev_lab.dev.branchactivity import UNKNOWN
from dev_lab.dev.branchprune import listing
from dev_lab.dev.branchset import BranchSetNotDeclared
from dev_lab.dev.forge import NoCredential, Transport, UnreadableRemote, fetch_origin, forge_transport
from dev_lab.dev.forgecarry import docs_only, part_standing
from dev_lab.dev.forgeclaim import CLAIMED, DONE, Claim, assess, forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecoalesce import behind
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed, within
from dev_lab.dev.forgehosts import RETIRE, HostCard, read_cards, serving_cards
from dev_lab.dev.forgephases import FETCH, Phases
from dev_lab.dev.forgeprovides import supplied, unserved
from dev_lab.dev.forgerequest import Declared, UndeclaredRequest, declared_request, request_context
from dev_lab.dev.forgescarce import unreached
from dev_lab.dev.forgeschedule import (
    NO_HOST,
    NOT_ADMITTED,
    candidates,
    host_weights,
    load_schedule,
    repo_name,
)
from dev_lab.dev.forgesettled import SettledHistories
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.platformparts import derived, origin_url, part_context
from dev_lab.dev.tickholder import span
from dev_lab.dev.unproduced import unproduced_waived

#: How a stale card reads: the host stopped publishing, and these are why a host stops.
_STALE = '  STALE (no tick published: host down, cron line gone, or its forge credential refused -- see its cron log)'

#: The queue's whole forge read, seconds: past it the queue names the call it waited on (NETWORK-RETRY-THEN-REPORT).
QUEUE_BUDGET_S = 90.0

__all__ = ['QUEUE_BUDGET_S', 'forge_queue', 'main', 'render', 'unadmitted', 'view']


def _stale(host: Mapping[str, Any], now: str) -> str:
    """Why a card is stale: the tick its cron line found holding the host when one said so, else :data:`_STALE`."""
    if not host['stale']:
        return ''
    if not (held := host.get('held')):
        return _STALE
    age = span((datetime.fromisoformat(now) - datetime.fromisoformat(held['since'])).total_seconds())
    return f'  tick held {age} in {held["phase"]} (pid {held["pid"]} since {held["since"]})'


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


def view(root: Path, client: Client, *, fetch: Callable[[Path], None] = fetch_origin) -> dict[str, Any]:
    """The whole picture as data: ``queue``, ``in_flight``, ``hosts``, ``starved`` (module docstring)."""
    schedule = load_schedule(root)  # the declared config refuses before any network call
    fetch(root)
    now = forge_now(client)
    cards, unbound = serving_cards(root, read_cards(client))
    ranked, in_flight = forge_queue(root, client, cards, now=now, schedule=schedule)
    repo = repo_name(client)
    live = [card for card in cards if not card.stale(now)]

    def row(item: Ranked) -> dict[str, Any]:
        return _row(item, [card.host for card in live if card.favors(item.candidate)])

    try:
        branches = [dataclasses.asdict(row) for row in listing(root, client, now=now)]
    except BranchSetNotDeclared as undeclared:  # the queue still reads; the branch rows say why they are absent
        branches = [{'action': 'unread', 'ref': '-', 'sha': '', 'rule': str(undeclared), 'idle_h': 0.0}]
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
        'starved': [row(item) for item in starved(ranked, {repo: schedule})],
        'unbound': [card.host for card in unbound],
    }


def forge_queue(
    root: Path, client: Client, cards: Sequence[HostCard], *, now: datetime, schedule: Schedule
) -> tuple[list[Ranked], list[dict[str, Any]]]:
    """The queue ACROSS hosts, ranked, each waiting candidate blocked by what every live card says; and in flight.

    Fetches nothing: the caller holds origin as fresh as it needs.
    """
    repo = repo_name(client)
    history = SettledHistories(client)  # one read per sha, none once settled (dev_lab.dev.forgesettled)

    policy = load_policy(root)
    declare = _declared_once()
    found = candidates(
        root, client, repo=repo, parts=lambda sha: derived(history(sha)), schedule=schedule, policy=policy, now=now,
        waived=lambda sha: unreached(root, client, policy.integration, sha, history(sha))
        | unproduced_waived(root, sha, history(sha)),
        prefetch=history.prefetch,
        declare=declare,
    )  # fmt: skip
    waiting, in_flight = _standing(found, history, now)
    cost = expected_cost(learned(origin_url(root)), schedule.prior_cost_h)
    read: dict[str, str] = {}

    def refused(one: Candidate) -> str:
        """Why *one* cannot be produced as its sha declares it: a request's producer, a part's vocabulary."""
        if one.kind == REQUEST:
            return _refused(lambda: declare(root, one.sha, one.producer, one.paths) and '')
        if one.sha not in read:
            read[one.sha] = _refused(lambda: declared_at(root, one.sha)[1] if one.sha else '')
        return read[one.sha]

    def carried_hold(one: Candidate) -> str:
        """Why *one* is never claimed: its part carries from a docs-only ancestor (DOCS-ONLY-CARRIES)."""
        if one.kind == REQUEST:
            return ''
        carry = docs_only(root, one.sha, part_standing(history, part_context(one.platform), now))
        return carry.hold if carry is not None else ''

    weights = host_weights(section('schedule'))
    ranked = [
        dataclasses.replace(
            item,
            blocked=refused(item.candidate)
            or carried_hold(item.candidate)
            or behind(root, item.candidate, schedule, history, now)
            or _why(item.candidate, cards, now),
        )
        for item in rank(waiting, {repo: schedule}, now, cost_h={repo: cost}, weights=weights)
    ]
    return ranked, in_flight


def _declared_once() -> Callable[..., Declared]:
    """:func:`declared_request`, answering each ``(sha, producer, paths)`` ONCE for this read -- its refusal too.

    The listing (:func:`~dev_lab.dev.forgeschedule.candidates`) and the refusal (:func:`forge_queue`) both ask of
    every request; each answer reads git and the learned table, and asked twice it cost ``forge queue`` ~21 s
    of a 91 s read (2026-11-18). Held for ONE read only: the learned price it carries moves between reads.
    """
    held: dict[tuple[str, str, tuple[str, ...]], Declared | UndeclaredRequest | OutdatedKit] = {}

    def declare(root: Path, sha: str, producer: str, paths: Sequence[str] = ()) -> Declared:
        key = (sha, producer, tuple(paths))
        if key not in held:
            try:
                held[key] = declared_request(root, sha, producer, paths)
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
        context = request_context(one.number) if one.kind == REQUEST else part_context(one.platform)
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


def _amounts(resources: Mapping[str, float] | str) -> str:
    if isinstance(resources, str):  # a whole-scope lease: 'all'
        return resources
    return ','.join(f'{name}={amount:g}' for name, amount in sorted(resources.items()))


def _holds(host: Mapping[str, Any]) -> str:
    """What a card holds; a STALE card's claims are unrenewed, so each is retaken once its lease lapses."""
    held = ', '.join(host['holds']) or 'nothing'
    return f'{held} (unrenewed: retaken once its lease lapses)' if host['stale'] and host['holds'] else held


def _flying(row: Mapping[str, Any]) -> str:
    """One in-flight line; a run that lost ids names the whole command that reads them."""
    progress = row['progress'] or 'no progress posted'
    door = f' -- read them: {forgerunshow.show_command(row["sha"])}' if forgerunshow.LOST.search(progress) else ''
    return f'  {row["candidate"]}  {row["owner"]} ({row["login"]})  {progress}{door}'


def _idle(hours: float | None) -> str:
    """A branch's idle time; :data:`~dev_lab.dev.branchactivity.UNKNOWN` when the forge could not date it (#1433)."""
    return UNKNOWN if hours is None else f'{hours:.0f} h'


def render(view_: Mapping[str, Any]) -> list[str]:
    """The view as the lines a human reads."""
    lines = [f'forge time {view_["now"]}', '', 'queue (highest score first; * = a host orders it first):']
    lines.append(f'  {"class":<12} {"value":>8} {"cost_h":>7} {"score":>9} {"wait_h":>7}  candidate -- blocked')
    lines += [
        f'  {r["class"]:<12} {r["value"]:>8.1f} {r["cost_h"]:>7.2f} {r["score"]:>9.2f} {r["wait_h"]:>7.1f}  '
        f'{r["candidate"]} -- {r["blocked"] or "claimable"}'
        + (f'  * priority on {", ".join(r["priority"])}' if r.get('priority') else '')
        for r in view_['queue']
    ] or ['  (empty)']
    lines += ['', 'in flight:']
    lines += [_flying(r) for r in view_['in_flight']] or ['  (none)']
    lines += ['', 'hosts:']
    lines += [
        line
        for h in view_['hosts']
        for line in (
            (
                f'  {h["host"]:<20} {h["platform"]:<8} ticked {h["ticked"]}{_stale(h, view_["now"])}  '
                f'supply {"none (stale)" if h["stale"] else _amounts(h["supply"])}  holds {_holds(h)}'
            ),
            *([f'    running {", ".join(h["running"])}'] if h.get('running') else []),
            *([f'    priority {Priority.of(h["priority"]).text()}'] if any(h.get('priority', {}).values()) else []),
            *([f'    serves {Serves(h["serves"]).text()}'] if h.get('serves', EVERY) != EVERY else []),
            *(f'    ALARM {a["kind"]}: {a["subject"]} -- {a["body"]}' for a in h.get('alarms', ())),
        )
    ] or ['  (no host has published a card)']
    if view_.get('unbound'):
        lines += ['', 'unbound seats (the family binds no role of this repo to them: their cards are not read):']
        lines += [f'  {host} -- retire its card: {RETIRE} {host}' for host in view_['unbound']]
    lines += ['', 'origin branches (undeclared, idle past the grace):']
    lines += [
        f'  {b["action"]:<9} {b["ref"]}  {b["sha"][:12]}  {b["rule"]}, idle {_idle(b["idle_h"])}'
        for b in view_.get('branches', ())
    ] or ['  (none)']
    lines += ['', 'starved:']
    lines += [f'  {r["candidate"]} waited {r["wait_h"]:.1f} h -- {r["blocked"]}' for r in view_['starved']] or [
        '  (none)'
    ]
    return lines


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

    ``queue --render N`` instead regenerates issue N's body from the leased task claims
    (:func:`~dev_lab.dev.issueclaim.render_queue`).

    ONE deadline, *budget_s* from the start, bounds the whole read: the fetch (every attempt and backoff,
    :func:`~dev_lab.dev.forge.fetch_origin`'s *deadline*) and then each forge call, cut to what the fetch
    left. A slow fetch therefore leaves the calls less, and a spent budget is named rather than waited out.
    *clock* is the monotonic clock the deadline and the phase timings read (a test injects one).
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge queue', description=(__doc__ or 'queue').splitlines()[0])
    parser.add_argument('--json', action='store_true', help='print the whole view as JSON')
    parser.add_argument(
        '--render', type=int, default=None, metavar='N',
        help="regenerate issue N's body from the leased claims on every tracked task issue",
    )  # fmt: skip
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    if args.render is not None:
        return issueclaim.render_main(root, args.render, env=env, transport=transport)
    phases = Phases(clock)
    try:
        deadline = clock() + budget_s
        bounded = within(phases.transport(transport), deadline, 'the queue', budget_s, now=clock)
        built = client_for(root, env=dict(os.environ) if env is None else env, transport=bounded)
        fetching = phases.timed(FETCH, fetch or functools.partial(fetch_origin, deadline=deadline))
        with phases.children():
            seen = view(root, built, fetch=fetching)
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError, ValueError) as failed:
        emit(f'[queue] {failed}{_where_it_went(failed, phases)}', err=True)
        emit(f'[queue] {phases.line()}', err=True)
        return 1
    emit(json.dumps(seen, indent=2) if args.json else '\n'.join(render(seen)))
    emit(f'[queue] {phases.line()}', err=bool(args.json))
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

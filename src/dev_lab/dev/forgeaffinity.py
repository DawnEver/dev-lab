"""HPC ACCOUNT AFFINITY -- which cluster accounts produce a verify part (user ruling 2026-10-30).

WHO IS AFFINED IS DECLARED ONCE PER ACCOUNT, on its own deploy table: a verify account's ``[deploy] repos`` row
carries ``verify = ["tests/*"]``, the status contexts of that repo it is the producer of
(:class:`dev_lab.dev.hpcaccount.spec.Repo`). Its tick reads that row (:func:`declared`) and publishes it on its host
card (``HostCard.verify``), so every other seat learns the affined accounts from the cards it already reads each
tick. No account name is written anywhere else.

BY DEFAULT RESEARCH AND VERIFY ACCOUNTS NEVER BORROW FROM EACH OTHER, in either direction. On a cluster seat (a
workstation and a request are never gated):

* an AFFINED seat orders a covered part before every other candidate (:func:`covers`, OR'd into its
  ``[priority]`` ordering, which stays as each machine file declares it), and claims it at once;
* any other seat -- the research accounts -- never claims a ``tests/<part>`` at all (user ruling 2026-12-03:
  research and verification accounts are strictly separate). It waits, named :data:`DEFERRED`, for the verify
  accounts, however long it has waited and however many are queued (:func:`defers`). When no LIVE affined card
  covers the part -- a dark verify fleet, or a part no ``verify`` row names -- it still waits, named
  :data:`NO_VERIFY_SEAT`: the cure is a live verification seat, never a research fallback.

The one way past it is the user's opt-in: ``verify->research`` in the expiring allocation record
(:data:`lab_commons.hpc.allocation.VERIFY_BORROWS_RESEARCH`, written by ``python -m dev_lab.dev.hpcaccount allocate
--until <iso> --borrow verify->research``). While it is unexpired a research seat claims any part as any seat.

A VERIFY ACCOUNT CAN BE HELD TO NAMED BRANCHES, OR TO NONE, FOR A WHILE, in one repo or in all (:func:`holds`): the
record's ``claims``, which lapse alone.

AMONG THE VERIFY ACCOUNTS, A PART GOES TO THE ONE WITH ROOM (:func:`roomier`): each claims alone, so the one whose
tick comes round first took everything (measured 2026-12-22: one account at 84 % of its file quota held 25 parts, the
other at 57 % held 5). A seat waits, named :data:`ROOMIER`, while another live card covering the part shows
:data:`TIMES_THE_ROOM` times its own free files and has cores and submits left. It never waits for an account near a
line of its quota (:data:`NEAR_ITS_QUOTA`), whatever files it shows: past the line it takes nothing (measured
2026-12-24: an account between 88 % and 91 % of its bytes showed a million free files, so the other left it the trunk,
and none ran it). It never waits for a card whose tick is held
(:meth:`~dev_lab.dev.forgehosts.HostCard.held_only`), nor for a head it already runs a part of: a second
account would build the same tree again.

An affined seat's own uncovered work -- another repo, research -- is never deferred. Nothing is reserved or
preempted.

THE RESEARCH SIDE reads the same cards. A workstation's ``python -m lab_commons.hpc plan|submit|retry`` loads
:func:`research_affinity` (entry point :data:`lab_commons.hpc.affinity.READER`): the verify accounts, so
:func:`lab_commons.hpc.affinity.place` keeps research off them unless the record opts ``research->verify`` in.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final, Protocol

from lab_commons.compute.model import REQUEST, Candidate, Supply
from lab_commons.hpc.allocation import RECORD as ALLOCATION
from lab_commons.hpc.allocation import VERIFY_BORROWS_RESEARCH, borrowing, claiming
from lab_commons.hpc.grants import Affinity

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehosts import HostCard, read_cards
from dev_lab.dev.forgerecords import read_named
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.spec import load
from dev_lab.dev.platformparts import part_context

__all__ = [
    'DEFERRED',
    'HELD',
    'NEAR_ITS_QUOTA',
    'NO_VERIFY_SEAT',
    'ROOMIER',
    'TIMES_THE_ROOM',
    'context_of',
    'covers',
    'declared',
    'deferral',
    'defers',
    'holds',
    'opened',
    'opted_in',
    'outside_claims',
    'repo_key',
    'research_affinity',
    'research_affinity_of',
    'roomier',
]

#: How a covered part a non-affined seat waits on is blocked: on its queue row and its host card.
DEFERRED: Final = 'deferred to the verify accounts'
#: Why a part waits that no live affined card covers: a research seat still never claims it (user ruling 2026-12-03).
NO_VERIFY_SEAT: Final = 'no verification seat live for'
#: How a candidate waits while the allocation record holds this account to other branches (:func:`holds`); the
#: record's key that holds it follows.
HELD: Final = 'the allocation holds'


#: How a part waits that a live verify account with more free files covers.
ROOMIER: Final = 'left to the account with more free files'
#: The card fact of an account whose quota, bytes or files, stands at or past the ``[retention]`` pressure line.
NEAR_ITS_QUOTA: Final = 'near_quota'
#: How many times this seat's free files another card must show: twice, so two accounts of like room both claim.
TIMES_THE_ROOM: Final = 2.0


class Here(Protocol):
    """What :func:`roomier` reads of this seat's claim pass: its room and the runs it holds, by sha."""

    @property
    def supply(self) -> Supply: ...
    @property
    def seat_runs(self) -> Mapping[str, str]: ...


def covers(patterns: Sequence[str], context: str) -> bool:
    """Whether *context* matches one of an affinity's *patterns* (fnmatch); ``''`` (a request) never does."""
    return bool(context) and any(fnmatchcase(context, one) for one in patterns)


def context_of(one: Candidate) -> str:
    """The status context of a part candidate; ``''`` for a request, which no affinity covers."""
    return '' if one.kind == REQUEST else part_context(one.platform)


def declared(path: Path, repo_url: str) -> tuple[str, ...]:
    """The ``verify`` patterns this account's ``[deploy]`` row for *repo_url* declares; ``()`` when none."""
    spec = load(path)
    want = _bare(repo_url)
    return next((repo.verify for repo in spec.repos if _bare(repo.url) == want), ()) if spec else ()


def repo_key(name: str) -> str:
    """How the record's ``claims`` name the repository ``<owner>/<name>`` or ``<name>``: bare, lower case."""
    return name.rpartition('/')[2].lower()


def holds(record: str | None, account: str, repo: str, now: datetime) -> Callable[[Candidate], str]:
    """Why verify *account* does not claim a candidate of *repo* while *record* holds it to branches; ``''``: it may.

    The allocation record's ``claims`` (:func:`lab_commons.hpc.allocation.claiming`, written by ``hpcaccount allocate
    --claims``, user ruling 2026-12-23) narrows until its own end and then lapses. A record no one can read narrows
    nothing: a broken narrowing must never stop the verification.
    """
    outside = _outside(record, account, repo, now)
    return lambda one: outside(one.ref)


def outside_claims(client: Callable[[], Client], account: str, repo: str) -> Callable[[str], str]:
    """Why a ref of *repo* is outside what *account* is held to (:func:`holds`); the record is read at the first ask.

    A record that cannot be read narrows nothing, as there.
    """

    @functools.cache
    def rule() -> Callable[[str], str]:
        try:
            raw = read_named(client(), ALLOCATION)
        except OSError, ValueError, ForgeCallFailed:
            raw = None
        return _outside(None if raw is None else raw.decode('utf-8'), account, repo, datetime.now(UTC))

    def why(ref: str) -> str:
        return rule()(ref)  # asked of the forge only once somebody asks

    return why


def _outside(record: str | None, account: str, repo: str, now: datetime) -> Callable[[str], str]:
    try:
        narrowed = claiming(record, account, repo_key(repo), now=now)
    except ValueError:
        narrowed = None

    def why(ref: str) -> str:
        if narrowed is None or ref in narrowed.branches:
            return ''
        to = ', '.join(sorted(narrowed.branches)) or 'no branch'
        return f'{HELD} {narrowed.key} to {to} until {narrowed.until.isoformat()} ({ref})'

    return why


def _bare(url: str) -> str:
    return url.strip().rstrip('/').removesuffix('.git').lower()


def defers(context: str, *, hosts: Sequence[str], borrow: bool) -> str:
    """Why a non-affined seat does not claim the part *context*, ``''`` when it may.

    *hosts* are the live affined seats covering it; with none the part still waits, named :data:`NO_VERIFY_SEAT`.
    *borrow* is the user's unexpired ``verify->research`` opt-in, the one way a research seat claims a part.
    """
    if borrow:
        return ''
    door = (
        'a research seat never claims a verify part unless the user opts in '
        f'(allocate --borrow {VERIFY_BORROWS_RESEARCH})'
    )
    if not hosts:
        return f'{DEFERRED}: {NO_VERIFY_SEAT} {context} -- bring a verification seat up; {door}'
    return f'{DEFERRED} ({", ".join(sorted(hosts))}): {door}'


def deferral(
    cards: Sequence[HostCard],
    *,
    now: datetime,
    borrow: bool,
    mine: Sequence[str] = (),
    here: Here | None = None,
    me: str = '',
) -> Callable[[Candidate], str]:
    """Why this seat defers a candidate (:func:`defers`), the live affined cards read once.

    *mine* is this seat's own affinity: an affined seat defers only what :func:`roomier` leaves to another affined
    one, reading its own room off *here* under the card name *me*. A request is never deferred.
    """
    live = [card for card in cards if card.verify and not card.stale(now)]
    leave = None if here is None else roomier(
        cards, me=me, files=here.supply.resources.get('files'), runs=here.seat_runs, now=now)  # fmt: skip

    def defer(wanted: Candidate) -> str:
        context = context_of(wanted)
        if not context:
            return ''
        if mine:
            return leave(wanted) if leave else ''
        return defers(context, hosts=[card.host for card in live if covers(card.verify, context)], borrow=borrow)

    return defer


def roomier(
    cards: Sequence[HostCard], *, me: str, files: float | None, runs: Collection[str], now: datetime
) -> Callable[[Candidate], str]:
    """Why this seat leaves a part to a verify account with more room; ``''`` when it may claim it.

    *me* is this seat's card name, *files* the files it may still write (``None``: no quota was read, so it leaves
    nothing), *runs* the shas it already holds a run of.
    """
    better = [
        card
        for card in cards
        if files is not None
        and card.host != me
        and card.verify
        and not card.stale(now)
        and not card.held_only(now)
        and not card.facts.get(NEAR_ITS_QUOTA)
        and float(card.supply.get('files', 0.0)) >= max(1.0, TIMES_THE_ROOM * files)
        and all(float(card.supply.get(name, 0.0)) >= 1 for name in ('cpu', 'submits'))
    ]

    def leave(wanted: Candidate) -> str:
        context = context_of(wanted)
        if not context or wanted.sha in runs:
            return ''
        host = next((card for card in better if covers(card.verify, context)), None)
        if host is None:
            return ''
        return f'{ROOMIER} ({host.host}: {float(host.supply["files"]):.0f} against {files:.0f} here)'

    return leave


def research_affinity_of(cards: Sequence[HostCard]) -> Affinity | None:
    """The verify accounts in *cards*, each by its Slurm user; ``None`` when none.

    A card names its seat ``<cluster>/<user>``; a public repository's opaque card
    (:func:`~dev_lab.dev.forgehosts.host_id`) names no account and is not read. A stale card still names its
    account: a dark verify account is still not research's.
    """
    users = frozenset(card.host.rpartition('/')[2] for card in cards if card.verify and '/' in card.host)
    return Affinity(verify=users) if users else None


def research_affinity(root: Path | None = None) -> Affinity | None:
    """:func:`research_affinity_of` the host cards on *root*'s forge (default: the working directory's).

    THE READER lab-commons loads (entry point :data:`lab_commons.hpc.affinity.READER`), so a workstation
    session's research submission keeps off the accounts that produce the forge's verify parts.
    """
    return research_affinity_of(read_cards(client_for(Path.cwd() if root is None else root)))


class _Ranks(Protocol):
    @property
    def candidate(self) -> Candidate: ...


def opened[R: _Ranks](ranked: Sequence[R], held: Callable[[Candidate], str], lines: list[str]) -> tuple[R, ...]:
    """*ranked* less what *held* (:func:`holds`) holds; each held part is named in *lines* as waiting."""
    kept = []
    for one in ranked:
        if why := held(one.candidate):
            lines.append(f'waiting {one.candidate.ref}@{one.candidate.sha[:12]}: {why}')
        else:
            kept.append(one)
    return tuple(kept)


def opted_in(client: Client, now: datetime) -> bool:
    """Whether the allocation record allows ``verify->research`` at *now*; an unreadable record allows nothing."""
    try:
        raw = read_named(client, ALLOCATION)
        return VERIFY_BORROWS_RESEARCH in borrowing(None if raw is None else raw.decode('utf-8'), now=now)
    except OSError, ValueError, ForgeCallFailed:
        return False


# HPC account affinity of verify parts, new here
__provenance__ = ('original',)

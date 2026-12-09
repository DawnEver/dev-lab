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

An affined seat's own uncovered work -- another repo, research -- is never deferred. Nothing is reserved or
preempted.

THE RESEARCH SIDE reads the same cards. A workstation's ``python -m lab_commons.hpc plan|submit|retry`` loads
:func:`research_affinity` (entry point :data:`lab_commons.hpc.affinity.READER`): the verify accounts, so
:func:`lab_commons.hpc.affinity.place` keeps research off them unless the record opts ``research->verify`` in.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final, Protocol

from lab_commons.compute.model import REQUEST, Candidate
from lab_commons.hpc.allocation import RECORD as ALLOCATION
from lab_commons.hpc.allocation import VERIFY_BORROWS_RESEARCH, borrowing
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
    'NO_VERIFY_SEAT',
    'claims_of',
    'context_of',
    'covers',
    'declared',
    'deferral',
    'defers',
    'holds',
    'opened',
    'opted_in',
    'research_affinity',
    'research_affinity_of',
]

#: How a covered part a non-affined seat waits on is blocked: on its queue row and its host card.
DEFERRED: Final = 'deferred to the verify accounts'
#: Why a part waits that no live affined card covers: a research seat still never claims it (user ruling 2026-12-03).
NO_VERIFY_SEAT: Final = 'no verification seat live for'
#: How a part this seat's ``[deploy]`` row narrows its claims away from waits (user ruling 2026-11-20).
HELD: Final = "held by this seat's [deploy] claims"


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


def claims_of(path: Path, repo_url: str) -> str:
    """The ``claims`` this account's ``[deploy]`` row for *repo_url* narrows to; ``''`` (everything) when none."""
    spec = load(path)
    want = _bare(repo_url)
    return next((repo.claims for repo in spec.repos if _bare(repo.url) == want), '') if spec else ''


def holds(claims: str, integration: str) -> Callable[[Candidate], str]:
    """Why a seat whose row declares *claims* does not claim a candidate; ``''`` when it may.

    ``"none"`` holds every part, ``"integration"`` every part but the *integration* branch's; undeclared holds none.
    Widening is the integrator's edit of the declaration, never a flag (user ruling 2026-11-20).
    """

    def held(one: Candidate) -> str:
        if claims == 'none' or (claims == 'integration' and one.ref != integration):
            return f'{HELD} = "{claims}" ({one.ref}): the integrator widens it in the account file'
        return ''

    return held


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
    cards: Sequence[HostCard], *, now: datetime, borrow: bool, mine: Sequence[str] = ()
) -> Callable[[Candidate], str]:
    """Why this seat defers a candidate (:func:`defers`), the live affined cards read once.

    *mine* is this seat's own affinity: an affined seat defers nothing, and a request is never deferred.
    """
    live = [card for card in cards if card.verify and not card.stale(now)]

    def defer(wanted: Candidate) -> str:
        context = context_of(wanted)
        if not context or mine:
            return ''
        return defers(context, hosts=[card.host for card in live if covers(card.verify, context)], borrow=borrow)

    return defer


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

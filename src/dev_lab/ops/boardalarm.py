"""THE BOARD ALARMS (D586 M2, M3): the tick says on the board what would otherwise stall landing in silence.

User ruling D586 (2026-12-07: the task.integrator credential lapsed unnoticed and landing stopped for ~17 h). Every
alarm is one post on the board issue (``[ops.breakglass.board]``), made ONCE per key -- the server keeps the keys it
posted -- each naming its cause and its door:

* M2, EXPIRY (:func:`expiring`): :attr:`~dev_lab.ops.config.Board.expiry_lead` (default 24 h) before the integrator
  role lapses -- the latest-expiring ``session.integrator`` / ``task.integrator`` consent credential the issuer's
  ledger records (:func:`integrator_grants`; the role lapses when the LAST of them does) -- or an open break-glass
  wave expires. These also go to the integrator through ``[alerts]``. A ledger this host cannot read is said once,
  never skipped silently;
* M3, OWED ACK (:func:`owed_acks`): a review-seat ``**LAND, pending ...**`` line (:func:`pending_lands`: a LAND
  waiting on an owner's ack) with no later post saying ``ack`` and naming its sha, past
  :attr:`~dev_lab.ops.config.Board.ack_owed` (default 1 h): it names the sha, the task and every seat the post asks;
* M3, IDLE (:func:`idle_seats`): a seat that posted on the board within the last :data:`ACTIVE_S` but nothing for
  :attr:`~dev_lab.ops.config.Board.idle` (default 120 min): it names the seat and the task its tag carries.

A seat is read from a post's tag line (``[Q5-1 · runtime-execution]``, ``[Rev·2·claude · v1-migration/...]``): the
last bracketed line opening the post, its first word the seat and its next field the item.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from dev_lab.ops.breakglassforge import Posted
from dev_lab.ops.config import Board
from dev_lab.ops.wave import Wave

__all__ = [
    'ACTIVE_S',
    'INTEGRATOR_ACTIONS',
    'Alarm',
    'Grant',
    'Pending',
    'expiring',
    'idle_seats',
    'integrator_grants',
    'owed_acks',
    'pending_lands',
    'seat_of',
    'seat_tag',
]

#: The consent actions granting the integrator role (:mod:`dev_lab.dev.hpcaccount.session`).
INTEGRATOR_ACTIONS: Final = ('session.integrator', 'task.integrator')
#: A seat silent longer than this is retired, not idle: the idle alarm watches only seats seen within it.
ACTIVE_S: Final = 24 * 3600.0

_TAG: Final = re.compile(r'^\[([^\]]+)\]')
_SEAT: Final = re.compile(r'^\s*([A-Za-z][A-Za-z0-9]*)\s*[-·]\s*(\d+)\b|^\s*([A-Za-z][A-Za-z0-9]*)')
_ASKED: Final = re.compile(r'\b([A-Z][A-Za-z]*\d*-\d+)\b')
_ACK: Final = re.compile(r'\back\b', re.IGNORECASE)
#: A review seat's bold LAND that waits on someone: ``**LAND, pending <what>**``.
_PENDING: Final = re.compile(r'\*\*LAND\b[^*]*\bpending\b[^*]*\*\*', re.IGNORECASE)
#: A head sha: 7-40 hex holding a digit (so no English word), never a ``c<digits>`` comment reference.
_SHA: Final = re.compile(r'\b(?!c\d+\b)(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b')


def seat_tag(seat: str) -> re.Pattern[str]:
    """The tag opening a post by *seat*: ``Rev-2`` matches ``[Rev·2·claude ...`` and ``[Rev-2 ...``."""
    name, _, number = seat.rpartition('-')
    if not name:
        return re.compile(rf'\[\s*{re.escape(seat)}\b')
    return re.compile(rf'\[\s*{re.escape(name)}\s*[-·]\s*{re.escape(number)}(?!\d)')


@dataclass(frozen=True)
class Pending:
    """One pending LAND line of the review seat: the shas it names, its text, and the post it is in."""

    shas: tuple[str, ...]
    text: str
    post: int


def pending_lands(bodies: Sequence[str], seat: str) -> list[Pending]:
    """Every ``**LAND, pending ...**`` line of *seat*'s posts among *bodies* (oldest first), in reading order."""
    tag = seat_tag(seat)
    return [
        Pending(tuple(dict.fromkeys(_SHA.findall(line))), line.strip(), at)
        for at, body in enumerate(bodies)
        if tag.search(body) is not None
        for line in body.splitlines()
        if _PENDING.search(line)
    ]


@dataclass(frozen=True)
class Alarm:
    """One board alarm: the key it is posted once under, its text, and whether the integrator is alerted too."""

    key: str
    text: str
    alert: bool = False


@dataclass(frozen=True)
class Grant:
    """One integrator credential the issuer granted: its id, action, subject and expiry (epoch seconds)."""

    id: str
    action: str
    subject: str
    expires: float


def integrator_grants(ledger: Path) -> list[Grant]:
    """Every integrator grant the issuer *ledger* records with its expiry; ``OSError`` when it cannot be read.

    No ledger yet is no grant. A ``granted`` line written before the issuer recorded ``expires`` is not counted.
    """
    if not ledger.exists():
        return []
    found: list[Grant] = []
    for line in ledger.read_text(encoding='utf-8').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('event') == 'granted' and event.get('action') in INTEGRATOR_ACTIONS and 'expires' in event:
            found.append(Grant(str(event['id']), event['action'], str(event['subject']), float(event['expires'])))
    return found


def _when(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat(timespec='minutes')


def _span(seconds: float) -> str:
    return f'{abs(seconds) / 3600:.1f} h'


def expiring(now: float, lead: float, *, waves: Iterable[Wave], grants: Sequence[Grant]) -> list[Alarm]:
    """M2: the integrator role, and each open wave, expiring within *lead* of *now* (or lapsed within *lead*)."""
    alarms: list[Alarm] = []
    if grants:
        last = max(grants, key=lambda one: one.expires)
        if now - lead < last.expires <= now + lead:
            left = last.expires - now
            said = f'expires in {_span(left)}' if left > 0 else f'EXPIRED {_span(left)} ago'
            alarms.append(Alarm(
                f'expiry:{last.id}',
                f'[land tick] the integrator role ({last.action} {last.subject}) {said} ({_when(last.expires)}); '
                'with it landing stops -- door: the integrator requests a new grant '
                '(`python -m dev_lab.dev.hpcaccount.session request --task <slug>`) and the user approves it',
                alert=True,
            ))  # fmt: skip
    alarms += [
        Alarm(
            f'wave:{wave.id}',
            f'[land tick] break-glass wave {wave.id} expires in {_span(wave.expires - now)} '
            f'({_when(wave.expires)}); the tick stops auto-landing then -- door: the user opens the next wave '
            '(`forge breakglass open`, with their code) before it lapses',
            alert=True,
        )
        for wave in waves
        if wave.closed is None and wave.expires - now <= lead
    ]
    return alarms


def seat_of(body: str) -> tuple[str, str] | None:
    """``(seat, item)`` from *body*'s tag line -- the last bracketed line opening it -- or ``None`` untagged."""
    tags = [found.group(1) for line in body.splitlines()[:4] if (found := _TAG.match(line.strip()))]
    if not tags:
        return None
    fields = [one.strip() for one in tags[-1].split(' · ')]
    seat = _SEAT.match(fields[0])
    if seat is None:
        return None
    name = f'{seat.group(1)}-{seat.group(2)}' if seat.group(1) else seat.group(3)
    return name, fields[-1] if len(fields) > 1 else ''


def owed_acks(posts: Sequence[Posted], board: Board, now: float) -> list[Alarm]:
    """M3: each review-seat LAND pending an ack, past :attr:`Board.ack_owed` with no later ack naming its sha."""
    alarms: list[Alarm] = []
    for said in pending_lands([one.body for one in posts], board.review_seat):
        at = said.post
        asked_at = posts[at].at
        if not said.shas or now - asked_at < board.ack_owed:
            continue
        later = [one.body for one in posts[at + 1 :]]
        if any(_ACK.search(body) and any(sha[:7] in body for sha in said.shas) for body in later):
            continue
        owers = [one for one in dict.fromkeys(_ASKED.findall(posts[at].body)) if one != board.review_seat]
        named = ', '.join(owers) or 'the owner the post names'
        sha = said.shas[0]
        alarms.append(Alarm(
            f'ack:{sha}:{asked_at:.0f}',
            f'[land tick] an ack is owed {_span(now - asked_at)} for {sha} by {named}: `{said.text[:160]}` -- '
            f'door: {named} posts one line `ack {board.review_seat} {sha} <paths>: no change`, or names another home',
        ))  # fmt: skip
    return alarms


def idle_seats(posts: Sequence[Posted], board: Board, now: float) -> list[Alarm]:
    """M3: each seat seen within :data:`ACTIVE_S` that has posted nothing for :attr:`Board.idle`."""
    last: dict[str, tuple[float, str]] = {}
    for one in posts:
        if (found := seat_of(one.body)) is not None:
            last[found[0]] = (one.at, found[1])
    return [
        Alarm(
            f'idle:{seat}:{at:.0f}',
            f'[land tick] seat {seat} ({item or "no item named"}) has posted nothing on #{board.issue} for '
            f'{_span(now - at)} -- door: {seat} posts its status (or that its `task next` is empty), or the '
            'integrator assigns it the next item',
        )
        for seat, (at, item) in sorted(last.items())
        if now - ACTIVE_S <= at <= now - board.idle
    ]

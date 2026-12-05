"""``forge try <paths>`` -- run named test files on a forge host NOW, or be told at once there is no room.

User ruling 2026-10-21: a try NEVER BLOCKS. It runs the repository's test producer over *paths* at ``HEAD`` as a
request (:data:`dev_lab.dev.forgerequest.TESTS`), PLACED by the markers its files carry
(:func:`dev_lab.dev.forgerequestpaths.placement`): on Linux for anything Linux can run, on a Windows host only for a
selection holding a ``jmag`` test.

ROOM IS READ, NOT WAITED FOR. The hosts' cards (:mod:`dev_lab.dev.forgehosts`) say what each host admitted against
on its last tick; a try is published only when some fresh card that RUNS it -- a cluster seat runs one only as the
repo's ``tests`` executor the roles bind, over a linux need-set (:func:`dev_lab.dev.forgetake.seat_runs`, #1480), and
only when it is a verification seat and the try fits the request bound its card carries
(:mod:`dev_lab.dev.forgeseatrequest`, user ruling 2026-12-03) -- admits its need-set and size now
(:func:`lab_commons.resources.admits`, the claim pass's own rule). None does: it prints ``no room``,
publishes nothing and exits 3. A published try carries a ``deadline`` (``--deadline``, default 15 min): a host
that has not claimed it by then refuses it on ``request/<n>`` as ``no room`` (:data:`dev_lab.dev.forgeschedule.
NO_ROOM`), so the session keeps working and reads the answer later (``forge status list <sha>``).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.box import GB
from lab_commons.compute.admission import Admission
from lab_commons.log import emit
from lab_commons.resources import admits

from dev_lab.dev.forge import _GIT, NoCredential, Transport, UnreadableRemote, fetch_origin, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehosts import HostCard, read_cards
from dev_lab.dev.forgenotice import duration
from dev_lab.dev.forgepublish import RequestRefused, publish
from dev_lab.dev.forgerequest import TESTS, Declared, UndeclaredRequest, declared_request
from dev_lab.dev.forgeschedule import load_schedule
from dev_lab.dev.forgeseatrequest import RequestBound
from dev_lab.dev.forgetake import seat_runs
from dev_lab.dev.hpcaccount.spec import RESEARCH
from dev_lab.dev.roles import TESTS as TESTS_ROLE
from dev_lab.dev.roles import Roles, performs_on, roles_at

__all__ = ['NO_ROOM_EXIT', 'main', 'room']

#: The exit code of a try no host has room for: nothing was published.
NO_ROOM_EXIT: Final = 3
_DEFAULT_DEADLINE: Final = '15 min'


def _admits(card: HostCard, declared: Declared, demand: dict[str, float]) -> Admission:
    """The engine's rule on what *card* says its host admitted against on its last tick."""
    free = {k: float(v) for k, v in card.supply.items() if isinstance(v, (int, float)) and v > 0}
    present = frozenset(free) | card.tools_present() | {card.platform}
    return admits(free, demand, present=present, needs=declared.needs, what=declared.name)


def _seat(card: HostCard, declared: Declared, *, roles: Roles) -> str:
    """Why the cluster seat *card* runs no try of *declared*: ``''`` when the roles bind it and any bound admits it."""
    if not seat_runs(declared, runs_tests=performs_on(roles, TESTS_ROLE, card.role)):
        return 'a cluster seat runs a request only as the tests executor the roles bind'
    if card.role == RESEARCH:
        return 'a research seat runs only a request its session pins to it: forge request tests --seat <account>'
    bound = RequestBound.of_card(card.requests)
    return '' if bound is None else bound.over(declared.cpu, declared.mem / GB, declared.wall)


def room(cards: Sequence[HostCard], declared: Declared, now: datetime, *, roles: Roles) -> tuple[list[str], list[str]]:
    """``(hosts with room, why each other card has none)`` for *declared* on *cards* as of *now*, under *roles*."""
    demand = {'cpu': declared.cpu, 'mem_gb': declared.mem / GB}
    fits, why = [], []
    for card in cards:
        if cause := card.staleness(now):
            why.append(f'{card.host}: card stale: {cause}')
        elif '/' in card.host and (refused := _seat(card, declared, roles=roles)):  # a seat is <cluster>/<account>
            why.append(f'{card.host}: {refused}')
        elif verdict := _admits(card, declared, demand):
            fits.append(card.host)
        else:
            why.append(f'{card.host}: {verdict.why}')
    return fits, why


def _head(root: Path) -> str:
    shown = _door.run(
        [_GIT, '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, encoding='utf-8', check=True
    )
    return shown.stdout.strip()


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] = fetch_origin,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """``forge try <paths>``: 0 published, 3 no room (nothing published), 2 refused, 1 the forge failed."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge try', description=__doc__.splitlines()[0])
    parser.add_argument('paths', nargs='+', help='the test files to run, at HEAD (which origin must serve)')
    parser.add_argument('--deadline', default=_DEFAULT_DEADLINE, help='how long a host may take to claim it')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        wait = duration('--deadline', args.deadline)
        fetch(root)
        sha = _head(root)
        declared = declared_request(root, sha, TESTS, tuple(args.paths))
        client = client_for(root, env=dict(os.environ) if env is None else env, transport=transport)
        now = clock()
        fits, why = room(read_cards(client), declared, now, roles=roles_at(root))
        if not fits:
            size = f'{declared.cpu:g} cpu, {declared.mem / GB:g} GiB'
            emit(f'[try] no room for {declared.part} ({size}); nothing published')
            for line in why:
                emit(f'  {line}')
            return NO_ROOM_EXIT
        issue = publish(
            root, client, TESTS, sha, label=load_schedule(root).request_label, paths=tuple(args.paths),
            deadline=now + wait,
        )  # fmt: skip
    except (UndeclaredRequest, RequestRefused, ValueError) as refused:
        emit(f'[try] refused, nothing published: {refused}', err=True)
        return 2
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[try] {failed}', err=True)
        return 1
    emit(f'#{issue.number} {issue.url} -- {declared.part} at {sha[:12]}; room on {", ".join(fits)}')
    return 0


__provenance__ = ('original',)

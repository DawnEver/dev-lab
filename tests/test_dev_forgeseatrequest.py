"""A verification cluster seat runs a request within its declared bound (user ruling 2026-12-03, translated).

PLANTED CONTROLS: a ``tests`` request inside ``[serve.requests]`` is claimed on a verification seat; one over the
bound waits naming the bound; a part left waiting for room on the seat keeps the seat (the request waits); a
research seat claims only a request its owning session pins to it; a seat with no ``[serve.requests]`` names the
table to declare. ``forge try`` judges a cluster card by the same bound.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from lab_commons.box import GB
from lab_commons.compute.model import REQUEST, Candidate, Resources, Supply

from dev_lab.dev.forgeclaim import Serving
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgerequest import SEAT_LABEL, TESTS, Declared, parse_seat, request_body
from dev_lab.dev.forgeseatrequest import RequestBound, bound_of, research_sessions, seat_collect
from dev_lab.dev.forgetake import ClaimPass
from dev_lab.dev.forgetry import room

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
SHA = 'a' * 40
PATHS = ('tests/test_a.py',)
BOUND = RequestBound(cpu=4.0, mem_gb=16.0, wall_s=7200.0, max_cores=6.0)
REQ = Candidate('r', 'main', SHA, 'linux', REQUEST, NOW, 'slurm:u', number=7, producer=TESTS, paths=PATHS)
PART = Candidate('r', 'main', 'b' * 40, 'base', 'part', NOW, 'slurm:u')


def _declared(cpu: float = 2.0, mem_gb: float = 4.0, wall_s: float = 3600.0, name: str = TESTS) -> Declared:
    return Declared(name, ('-m', 'x', '--', *PATHS), frozenset({'linux'}), cpu, mem_gb * GB, wall_s)


def _seat(
    role: str = 'verification', bound: RequestBound | None = BOUND, declared: Declared | None = None
) -> ClaimPass:
    none = cast('Any', None)
    taken = ClaimPass(
        Path(), none, Serving('linux', 'ada/alice'), none, NOW, none, None, dry_run=True, repo='r',
        supply=Supply('slurm:u', Resources({'cpu': 64.0, 'mem_gb': 256.0})),
        size=lambda _w, _n: {'cpu': 1.0}, seat_role=role, request_bound=bound,
    )  # fmt: skip
    taken.requests[SHA, TESTS, PATHS] = declared or _declared()
    return taken


def test_a_request_within_the_bound_is_claimed_on_a_verification_seat() -> None:
    assert _seat()._seat_refusal(REQ) == ''


def test_a_request_over_the_bound_waits_naming_the_bound() -> None:
    why = _seat(declared=_declared(cpu=8.0))._seat_refusal(REQ)
    assert 'cpu 8 > 4' in why
    assert '[serve.requests]' in why
    assert 'wall' in _seat(declared=_declared(wall_s=3 * 3600.0))._seat_refusal(REQ)


def test_max_cores_holds_a_request_past_the_cores_running_requests_hold() -> None:
    taken = _seat()
    taken.seat_runs['c' * 40] = 'request/3'
    taken.request_cores = 5.0
    why = taken._seat_refusal(REQ)
    assert 'max_cores 6' in why
    assert 'hold 5 core(s)' in why
    taken.request_cores = 4.0
    assert taken._seat_refusal(REQ) == '', 'PLANTED CONTROL: 4 held + 2 asked fits 6'


def test_part_work_keeps_priority_on_the_seat() -> None:
    taken = _seat()
    taken.parts_waiting = PART.key
    why = taken._seat_refusal(REQ)
    assert PART.key in why
    assert 'parts keep priority' in why


def _pinned(seat: str, host: str = 'box-a') -> Candidate:
    return dataclasses.replace(REQ, labels=(f'{SEAT_LABEL}{seat}',), origin_host=host)


def _research() -> ClaimPass:
    taken = _seat(role='research')
    taken.research_sessions = {'alice': 'box-a'}
    return taken


def test_a_research_seat_claims_only_a_request_its_owning_session_pins_to_it() -> None:
    assert _research()._seat_refusal(_pinned('alice')) == ''
    assert 'unpinned request' in _research()._seat_refusal(REQ)
    assert 'belongs to session box-a; this request came from box-b' in _research()._seat_refusal(
        _pinned('alice', 'box-b')
    )
    assert 'pinned to seat bob' in _research()._seat_refusal(_pinned('bob'))
    unowned = _seat(role='research')
    assert 'declares no owning session' in unowned._seat_refusal(_pinned('alice'))


def test_a_research_seat_keeps_the_bound_and_max_cores() -> None:
    assert 'cpu 8 > 4' in _research_with(_declared(cpu=8.0))._seat_refusal(_pinned('alice'))
    held = _research()
    held.request_cores = 5.0
    assert 'max_cores 6' in held._seat_refusal(_pinned('alice'))


def _research_with(declared: Declared) -> ClaimPass:
    taken = _seat(role='research', declared=declared)
    taken.research_sessions = {'alice': 'box-a'}
    return taken


def test_a_verification_seat_leaves_a_request_pinned_elsewhere() -> None:
    assert 'pinned to seat bob' in _seat()._seat_refusal(_pinned('bob'))
    assert _seat()._seat_refusal(_pinned('alice')) == '', 'PLANTED CONTROL: pinned to itself'


def test_another_role_never_claims_a_request() -> None:
    assert 'only a verification seat' in _seat(role='')._seat_refusal(REQ)


def test_the_seat_pin_round_trips_through_the_body() -> None:
    body = request_body(TESTS, SHA, PATHS, seat='rsa1', host='box-a')
    assert parse_seat(body) == 'rsa1'
    assert 'host = "box-a"' in body
    assert parse_seat(request_body(TESTS, SHA, PATHS)) == ''


def test_research_sessions_read_the_family_grants() -> None:
    hpc = {
        'grant': [
            {'user': 'rsa1', 'role': 'research', 'session': 'box-a'},
            {'user': 'rsv1', 'role': 'verification', 'session': 'box-z'},
            {'user': 'rsa2', 'role': 'research'},
        ]
    }
    assert research_sessions(hpc) == {'rsa1': 'box-a'}


def test_a_seat_without_a_bound_names_the_table() -> None:
    assert '[serve.requests]' in _seat(bound=None)._seat_refusal(REQ)


def test_only_the_tests_producer_runs_as_a_cluster_part() -> None:
    assert 'only the' in _seat(declared=_declared(name='femm_goldens'))._seat_refusal(REQ)


def test_a_request_waits_while_a_run_of_its_commit_holds_the_seat() -> None:
    taken = _seat(bound=RequestBound(4.0, 16.0, 7200.0, 16.0))
    taken.seat_runs[SHA] = 'tests/base'
    assert 'run of its commit' in taken._seat_refusal(REQ)


def test_bound_of_reads_the_table_and_refuses_a_bad_key() -> None:
    table = {'requests': {'cpu': 4, 'mem': '16 GiB', 'wall': '2 h', 'max_cores': 6}}
    assert bound_of(table) == BOUND
    assert bound_of({}) is None
    with pytest.raises(ValueError, match='max_cores'):
        bound_of({'requests': {'cpu': 4, 'mem': '16 GiB', 'wall': '2 h'}})
    with pytest.raises(ValueError, match='cpu <= max_cores'):
        bound_of({'requests': {**table['requests'], 'cpu': 8}})
    with pytest.raises(ValueError, match='gpu'):
        bound_of({'requests': {**table['requests'], 'gpu': 1}})


def test_seat_collect_quotes_the_paths() -> None:
    assert seat_collect(('tests/test_a.py', 'tests/b c.py')) == "tests/test_a.py 'tests/b c.py'"


def _card(host: str, role: str = '', requests: dict[str, float] | None = None) -> HostCard:
    supply = {'cpu': 64.0, 'mem_gb': 256.0, 'linux': 64.0}
    return HostCard(
        host=host, login='x', platform='linux', ticked=NOW.isoformat(), supply=supply, role=role,
        requests=requests or {},
    )  # fmt: skip


def test_try_judges_a_cluster_card_by_its_request_bound() -> None:
    cards = (
        _card('ada/alice', 'verification', BOUND.card()),
        _card('ada/rex', 'research', BOUND.card()),
        _card('ada/vic', 'verification'),
    )
    fits, why = room(cards, _declared(), NOW)
    assert fits == ['ada/alice']
    said = '\n'.join(why)
    assert 'ada/rex: a research seat runs only a request its session pins to it' in said
    assert 'ada/vic:' in said
    assert '[serve.requests]' in said
    fits, why = room(cards[:1], _declared(mem_gb=32.0), NOW)
    assert fits == []
    assert 'mem 32 GiB > 16 GiB' in why[0]

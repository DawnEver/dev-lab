"""A verification cluster seat runs a request within its declared bound (user ruling 2026-12-03, translated).

PLANTED CONTROLS: a ``tests`` request inside ``[serve.requests]`` is claimed on a verification seat; one over the
bound waits naming the bound; a part left waiting for room on the seat keeps the seat (the request waits); a
research seat claims only a request pinned for the task the allocation record assigns it; a seat with no
``[serve.requests]`` names the table to declare. ``forge try`` judges a cluster card by the same bound.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from lab_commons.box import GB
from lab_commons.compute.model import REQUEST, Candidate, Resources, Supply
from lab_commons.hpc.allocation import Allocation, render

from dev_lab.dev._forgeschedule_requests import pin_labels
from dev_lab.dev.forgeclaim import Serving
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgerequest import SEAT_LABEL, TASK_LABEL, TESTS, Declared, parse_seat, parse_task, request_body
from dev_lab.dev.forgeseatrequest import ASSIGN_DOOR, RequestBound, bound_of, seat_collect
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


def _pinned(seat: str, task: str = 'toolchain') -> Candidate:
    return dataclasses.replace(REQ, labels=(f'{SEAT_LABEL}{seat}', f'{TASK_LABEL}{task}'))


def _record(accounts: dict[str, str], hours: float = 1.0) -> str:
    return render(Allocation(NOW + timedelta(hours=hours), {}, accounts=accounts))


def _research(declared: Declared | None = None, record: str | None = None) -> ClaimPass:
    taken = _seat(role='research', declared=declared)
    taken.allocation = _record({'alice': 'toolchain'}) if record is None else record
    return taken


def test_a_research_seat_claims_only_a_request_pinned_for_the_task_the_record_assigns_it() -> None:
    assert _research()._seat_refusal(_pinned('alice')) == ''
    assert 'unpinned request' in _research()._seat_refusal(REQ)
    other = _research()._seat_refusal(_pinned('alice', 'migration'))
    assert 'assigned to task toolchain, not migration' in other
    assert ASSIGN_DOOR in other
    assert 'pinned to seat bob' in _research()._seat_refusal(_pinned('bob'))
    unassigned = _research(record=_record({'carol': 'toolchain'}))._seat_refusal(_pinned('alice'))
    assert 'is unassigned' in unassigned
    assert ASSIGN_DOOR in unassigned
    assert 'is expired' in _research(record=_record({'alice': 'toolchain'}, hours=-1))._seat_refusal(_pinned('alice'))
    none = _seat(role='research')
    assert 'is unassigned' in none._seat_refusal(_pinned('alice')), 'no record at all: unassigned'


def test_a_research_seat_keeps_the_bound_and_max_cores() -> None:
    assert 'cpu 8 > 4' in _research(_declared(cpu=8.0))._seat_refusal(_pinned('alice'))
    held = _research()
    held.request_cores = 5.0
    assert 'max_cores 6' in held._seat_refusal(_pinned('alice'))


def test_a_verification_seat_leaves_a_request_pinned_elsewhere() -> None:
    assert 'pinned to seat bob' in _seat()._seat_refusal(_pinned('bob'))
    assert _seat()._seat_refusal(_pinned('alice')) == '', 'PLANTED CONTROL: pinned to itself'


def test_another_role_never_claims_a_request() -> None:
    assert 'only a verification seat' in _seat(role='')._seat_refusal(REQ)


def test_the_seat_and_task_ride_the_body_onto_the_job() -> None:
    body = request_body(TESTS, SHA, PATHS, seat='rsa1', task='toolchain')
    assert (parse_seat(body), parse_task(body)) == ('rsa1', 'toolchain')
    assert pin_labels(body) == (f'{SEAT_LABEL}rsa1', f'{TASK_LABEL}toolchain')
    assert pin_labels(request_body(TESTS, SHA, PATHS)) == ()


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

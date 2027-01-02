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

from dev_lab.dev.forgeclaim import Serving
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgerequest import TESTS, Declared
from dev_lab.dev.forgerequestline import SEAT_LABEL, TASK_LABEL, parse_line, request_line
from dev_lab.dev.forgeseatrequest import ASSIGN_DOOR, RequestBound, assignment_refusal, bound_of, seat_collect
from dev_lab.dev.forgetake import ClaimPass
from dev_lab.dev.forgetry import room
from dev_lab.dev.roles import HPC, Executor, Roles

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
SHA = 'a' * 40
PATHS = ('tests/test_a.py',)
BOUND = RequestBound(cpu=4.0, mem_gb=16.0, wall_s=7200.0)
#: The seat grant's request cap (user 2026-12-10: 16 outside CI), here 6, named by its source.
CAP = (6.0, 'uon-free request_cores = 6')
#: The roles binding the repo's tests to the verification seats of the cluster (#1480).
_VERIFICATION_TESTS = Roles({'tests': Executor(HPC, cluster='ada', grant_role='verification')})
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
        size=lambda _w, _n: {'cpu': 1.0}, seat_role=role, request_bound=bound, request_cap=CAP,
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


def test_the_request_cap_holds_a_request_past_the_cores_running_requests_hold() -> None:
    taken = _seat()
    taken.seat_runs['c' * 40] = 'request/3'
    taken.request_cores = 5.0
    why = taken._seat_refusal(REQ)
    assert 'past the request cap uon-free request_cores = 6' in why
    assert 'hold 5 core(s)' in why
    taken.request_cores = 4.0
    assert taken._seat_refusal(REQ) == '', 'PLANTED CONTROL: 4 held + 2 asked fits 6'


def test_part_work_keeps_priority_on_the_seat() -> None:
    taken = _seat()
    taken.parts_waiting = PART.key
    why = taken._seat_refusal(REQ)
    assert PART.key in why
    assert 'parts keep priority' in why
    taken.now = NOW + timedelta(minutes=61)
    assert taken._seat_refusal(REQ) == '', 'a request that waited an hour is served: some part always waits'


def _pinned(seat: str, task: str = 'toolchain') -> Candidate:
    return dataclasses.replace(REQ, labels=(f'{SEAT_LABEL}{seat}', f'{TASK_LABEL}{task}'))


def _record(accounts: dict[str, str], hours: float | None = 1.0) -> str:
    expires = None if hours is None else NOW + timedelta(hours=hours)
    return render(Allocation(expires, {}, accounts={a: frozenset(t.split(',')) for a, t in accounts.items()}))


def _research(declared: Declared | None = None, record: str | None = None) -> ClaimPass:
    taken = _seat(role='research', declared=declared)
    taken.allocation = _record({'alice': 'toolchain'}) if record is None else record
    return taken


def test_a_research_seat_claims_only_a_request_pinned_for_the_task_the_record_assigns_it() -> None:
    assert _research()._seat_refusal(_pinned('alice')) == ''
    assert 'unpinned request' in _research()._seat_refusal(REQ)
    other = _research()._seat_refusal(_pinned('alice', 'migration'))
    assert 'assigned to task(s) toolchain, not migration' in other
    assert ASSIGN_DOOR in other
    assert 'pinned to seat bob' in _research()._seat_refusal(_pinned('bob'))
    unassigned = _research(record=_record({'carol': 'toolchain'}))._seat_refusal(_pinned('alice'))
    assert 'is unassigned' in unassigned
    assert ASSIGN_DOOR in unassigned
    assert 'is expired' in _research(record=_record({'alice': 'toolchain'}, hours=-1))._seat_refusal(_pinned('alice'))
    none = _seat(role='research')
    assert 'is unassigned' in none._seat_refusal(_pinned('alice')), 'no record at all: unassigned'


def test_a_research_seat_serves_every_task_it_is_assigned_with_no_expiry() -> None:
    """User ruling 2026-12-20: many-to-many, no time limit; the bare slug matches the request's slug@authority."""
    shared = _research(record=_record({'alice': 'toolchain,migration'}, hours=None))
    assert shared._seat_refusal(_pinned('alice', 'toolchain@abc123')) == ''
    assert shared._seat_refusal(_pinned('alice', 'migration@def456')) == ''
    exact = _research(record=_record({'alice': 'toolchain@abc123'}, hours=None))
    assert exact._seat_refusal(_pinned('alice', 'toolchain@abc123')) == ''
    # Planted control: another authority under the same slug is another task.
    assert 'not toolchain@zzz' in exact._seat_refusal(_pinned('alice', 'toolchain@zzz'))
    assert '<task slug>' in ASSIGN_DOOR
    assert '--until' not in ASSIGN_DOOR


def test_a_research_seat_keeps_the_bound_and_the_request_cap() -> None:
    assert 'cpu 8 > 4' in _research(_declared(cpu=8.0))._seat_refusal(_pinned('alice'))
    held = _research()
    held.request_cores = 5.0
    assert 'request_cores = 6' in held._seat_refusal(_pinned('alice'))


def test_a_verification_seat_leaves_a_request_pinned_elsewhere() -> None:
    assert 'pinned to seat bob' in _seat()._seat_refusal(_pinned('bob'))
    assert _seat()._seat_refusal(_pinned('alice')) == '', 'PLANTED CONTROL: pinned to itself'


def test_the_roles_binding_not_the_role_name_admits_a_non_research_seat() -> None:
    """#1480: which seat runs a request is the roles binding (forgetake.seat_runs), judged before this refusal."""
    assert _seat(role='')._seat_refusal(REQ) == ''
    assert 'pinned to seat bob' in _seat(role='')._seat_refusal(_pinned('bob')), 'PLANTED CONTROL: a pin still binds'


def test_the_seat_and_task_ride_the_asker_line_onto_the_job() -> None:
    pinned = parse_line(request_line('bob', PATHS, seat='rsa1', task='toolchain'))
    assert pinned is not None
    assert (pinned.seat, pinned.task) == ('rsa1', 'toolchain')
    assert pinned.labels == (f'{SEAT_LABEL}rsa1', f'{TASK_LABEL}toolchain')
    plain = parse_line(request_line('bob', PATHS))
    assert plain is not None
    assert plain.labels == ()


def test_a_seat_without_a_bound_is_capped_only_by_the_roles_binding() -> None:
    assert _seat(bound=None)._seat_refusal(REQ) == ''
    assert 'cpu 8 > 4' in _seat(declared=_declared(cpu=8.0))._seat_refusal(REQ), 'PLANTED CONTROL: a bound caps'


def test_only_the_tests_producer_runs_as_a_cluster_part() -> None:
    assert 'only the' in _seat(declared=_declared(name='femm_goldens'))._seat_refusal(REQ)


def test_a_request_waits_while_a_run_of_its_commit_holds_the_seat() -> None:
    taken = _seat(bound=RequestBound(4.0, 16.0, 7200.0))
    taken.seat_runs[SHA] = 'tests/base'
    assert 'run of its commit' in taken._seat_refusal(REQ)


def test_bound_of_reads_the_table_and_refuses_a_bad_key() -> None:
    table = {'requests': {'cpu': 4, 'mem': '16 GiB', 'wall': '2 h'}}
    assert bound_of(table) == BOUND
    assert bound_of({}) is None
    with pytest.raises(ValueError, match='max_cores'):
        bound_of({'requests': {**table['requests'], 'max_cores': 6}})  # the cap is the grant's request_cores
    with pytest.raises(ValueError, match='cpu must be a positive'):
        bound_of({'requests': {**table['requests'], 'cpu': 0}})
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
    fits, why = room(cards, _declared(), NOW, roles=_VERIFICATION_TESTS)
    assert fits == ['ada/alice', 'ada/vic'], 'a bound seat without [serve.requests] is capped by nothing more'
    assert why == ['ada/rex: a cluster seat runs a request only as the tests executor the roles bind']
    both = Roles({'tests': Executor(HPC, cluster='ada', grant_role='research')})
    said = room(cards[1:2], _declared(), NOW, roles=both)[1]
    assert 'ada/rex: a research seat runs only a request its session pins to it' in said[0]
    fits, why = room(cards[:1], _declared(mem_gb=32.0), NOW, roles=_VERIFICATION_TESTS)
    assert fits == []
    assert 'mem 32 GiB > 16 GiB' in why[0]


def test_a_grants_name_is_refused_naming_the_account_the_task_holds() -> None:
    """2027-01-02: a seat asked for ``ada-alice``, its TASK.md's grant name, and was told only "unassigned"."""
    record = _record({'alice': 'motor', 'bob': 'other'})
    said = assignment_refusal(record, 'ada-alice', 'motor@home', now=NOW)
    assert 'task motor@home holds alice there: name one of these' in said
    assert 'holds' not in assignment_refusal(record, 'ada-alice', 'third', now=NOW)
    assert 'holds' not in assignment_refusal(None, 'alice', 'motor', now=NOW)

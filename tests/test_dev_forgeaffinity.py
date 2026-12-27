"""HPC ACCOUNT AFFINITY (user ruling 2026-10-30): verify accounts claim a verify part; research never borrows it."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from lab_commons.compute.model import INTEGRATION, REQUEST, Candidate
from lab_commons.hpc.affinity import READER
from lab_commons.hpc.allocation import Allocation, parse_claims, render
from lab_commons.hpc.grants import Affinity
from lab_commons.hpc.shell import FULL

from dev_lab.dev import forgeaffinity, forgehosts
from dev_lab.dev.forgeaffinity import (
    DEFERRED,
    HELD,
    NEAR_ITS_QUOTA,
    NO_VERIFY_SEAT,
    ROOMIER,
    covers,
    declared,
    deferral,
    defers,
    holds,
    roomier,
)
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.hpcaccount import spec

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)


def _card(host: str, *, verify=('tests/*',), at: datetime = NOW) -> HostCard:
    return HostCard(host, 'bot', 'linux', at.isoformat(), verify=verify)


def _part(sha: str, *, age_min: float, kind: str = INTEGRATION) -> Candidate:
    return Candidate('o/r', 'integrate/main', sha, 'base', kind, NOW - timedelta(minutes=age_min), FULL)


def _deferral(cards: list[HostCard], *, borrow: bool = False) -> Callable[[Candidate], str]:
    return deferral(cards, now=NOW, borrow=borrow)


def test_an_affined_seat_orders_a_covered_part_first_and_nothing_else() -> None:
    assert covers(('tests/*',), 'tests/base')
    assert not covers((), 'tests/base'), 'PLANTED CONTROL: an account declaring no affinity lifts nothing'
    assert not covers(('tests/*',), ''), 'a request has no part context: no affinity covers it'


def test_a_research_seat_never_claims_a_verify_part_even_after_30_min_and_on_a_backlog() -> None:
    """User ruling 2026-10-30: no grace, no backlog release -- the part waits for the verify accounts."""
    backlog = [_part(f'{n:040x}', age_min=30 + n) for n in range(5)]
    defer = _deferral([_card('ada/v1')])
    assert all(defer(one).startswith(DEFERRED) for one in backlog)
    assert deferral([_card('ada/v1')], now=NOW, borrow=False, mine=('tests/*',))(backlog[0]) == '', (
        'PLANTED CONTROL: the verify seat itself claims it'
    )


def test_with_no_live_verify_card_a_research_seat_still_never_claims_and_names_why() -> None:
    """User ruling 2026-12-03: research and verify accounts are strictly separate -- no dark-fleet fallback."""
    old = _part('a' * 40, age_min=1)
    why = f'{NO_VERIFY_SEAT} tests/base'
    for cards in ([], [_card('ada/v1', at=NOW - timedelta(days=1))], [_card('ada/r2', verify=())]):
        assert why in _deferral(cards)(old), cards
        assert _deferral(cards)(old).startswith(DEFERRED), 'it waits like any deferred part: no idle alarm'
    assert NO_VERIFY_SEAT not in _deferral([_card('ada/v1')])(old), 'PLANTED CONTROL: a live verify card is named'


def test_a_research_seat_never_claims_a_part_no_verify_row_covers() -> None:
    gpu = Candidate('o/r', 'integrate/main', 'b' * 40, 'gpu', INTEGRATION, NOW, FULL)
    assert f'{NO_VERIFY_SEAT} tests/gpu' in _deferral([_card('ada/v1', verify=('tests/base',))])(gpu)
    assert deferral([], now=NOW, borrow=False, mine=('tests/base',))(gpu) == '', (
        "PLANTED CONTROL: an affined seat's own uncovered work is never deferred"
    )


def test_only_the_users_opt_in_lets_a_research_seat_claim_a_verify_part() -> None:
    old = _part('a' * 40, age_min=1)
    assert _deferral([_card('ada/v1')], borrow=True)(old) == ''
    assert _deferral([], borrow=True)(old) == '', 'the opt-in also opens a part no live verify seat covers'
    assert defers('tests/base', hosts=['ada/v1'], borrow=False).startswith(DEFERRED), (
        'PLANTED CONTROL: without it, it waits'
    )


def _roomy(host: str, files: float, *, cpu: float = 90.0, held: bool = False) -> HostCard:
    at = NOW - timedelta(hours=1) if held else NOW
    seen = {'pid': 1, 'since': at.isoformat(), 'phase': 'sweep', 'seen': NOW.isoformat()} if held else {}
    supply = {'files': files, 'cpu': cpu, 'submits': 99.0}
    return dataclasses.replace(_card(host, at=at), supply=supply, held=seen)


def test_a_part_goes_to_the_verify_account_with_room_only_while_it_can_take_it() -> None:
    """Measured 2026-12-22: the account at 84 % of its files held 25 parts, the one at 57 % held 5.

    PLANTED CONTROLS: like room, no core left, a held tick, a quota near its line, no quota read here, and a head
    this seat already runs.
    """
    part = _part('a' * 40, age_min=1)

    def leaves(card: HostCard, *, files: float | None = 300_000, runs: tuple[str, ...] = ()) -> str:
        return roomier([_roomy('ada/me', 1e9), card], me='ada/me', files=files, runs=runs, now=NOW)(part)

    assert leaves(_roomy('ada/other', 900_000)).startswith(ROOMIER)
    assert leaves(_roomy('ada/other', 500_000)) == ''
    assert leaves(_roomy('ada/other', 900_000, cpu=0)) == ''
    assert leaves(_roomy('ada/other', 900_000, held=True)) == ''
    near = dataclasses.replace(_roomy('ada/other', 900_000), facts={NEAR_ITS_QUOTA: True})
    assert leaves(near) == '', 'its bytes are near their line: past it the account takes nothing'
    assert leaves(_roomy('ada/other', 900_000), files=None) == ''
    assert leaves(_roomy('ada/other', 900_000), runs=(part.sha,)) == ''


def test_a_request_is_never_deferred() -> None:
    request = _part('c' * 40, age_min=1, kind=REQUEST)
    assert _deferral([_card('ada/v1')])(request) == ''


def test_a_seat_reads_its_affinity_off_its_own_deploy_row(tmp_path: Path) -> None:
    rows = (
        spec.Repo('r', 'https://forge.example.org/o/r.git', 'main', verify=('tests/*',)),
        spec.Repo('q', 'https://forge.example.org/o/q', 'main'),
    )
    path = tmp_path / 'config.toml'
    path.write_text(spec.render(spec.Deployment('h', '/scratch/h', '3.13', rows)), encoding='utf-8')
    assert declared(path, 'https://forge.example.org/o/r') == ('tests/*',)
    assert declared(path, 'https://forge.example.org/o/q.git') == (), 'PLANTED CONTROL: q declares none'
    assert declared(tmp_path / 'absent.toml', 'https://forge.example.org/o/r') == (), 'a workstation has no [deploy]'


def _seat(host: str, *, verify=('tests/*',), at: datetime = NOW) -> HostCard:
    return HostCard(host, 'bot', 'linux', at.isoformat(), verify=verify)


def test_research_reads_the_verify_accounts_off_the_host_cards() -> None:
    """The one source: each verify account's card, live or stale -- a dark verify account is still not research's."""
    cards = [
        _seat('ada/live'),
        _seat('ada/gpu', verify=('tests/gpu',)),
        _seat('ada/gone', at=NOW - timedelta(days=1)),
        _seat('ada/research', verify=()),
        _seat(forgehosts.host_id('ada/opaque')),
        _seat('box', verify=()),
    ]
    held = forgeaffinity.research_affinity_of(cards)
    assert held == Affinity(verify=frozenset({'live', 'gpu', 'gone'}))


def test_with_no_affinity_declared_on_any_card_the_reader_returns_none() -> None:
    """PLANTED CONTROL: research placement stays exactly as it was when no account declares ``verify``."""
    assert forgeaffinity.research_affinity_of([_seat('ada/a', verify=()), _seat('box', verify=())]) is None


def test_the_reader_is_installed_where_lab_commons_looks_for_it() -> None:
    (point,) = entry_points(group=READER)
    assert point.load() is forgeaffinity.research_affinity


def test_an_account_held_to_branches_claims_no_other_until_it_lapses() -> None:
    """User ruling 2026-12-23: the narrowing is the allocation record's, and it ends by itself."""
    until = NOW + timedelta(hours=9)
    record = render(Allocation(None, {}, claims=parse_claims(['integrate/main', 'v2=pr/x']), claims_until=until))
    tip = _part('a' * 40, age_min=1)
    head = Candidate('o/r', 'pr/x', 'b' * 40, 'base', INTEGRATION, NOW, FULL)
    held = holds(record, 'v1', 'o/r', NOW)
    assert held(tip) == ''
    assert held(head).startswith(HELD)
    assert 'pr/x' in held(head)
    assert until.isoformat() in held(head), 'the reason names the end, so nobody hunts for who stopped it'
    assert holds(record, 'v2', 'o/r', NOW)(head) == '', 'an account the table names is held to its own branches'
    assert holds(record, 'v2', 'o/r', NOW)(tip).startswith(HELD)
    unread = '{"claims": 3}'
    for free in (holds(record, 'v1', 'o/r', until), holds(None, 'v1', 'o/r', NOW), holds(unread, 'v1', 'o/r', NOW)):
        assert free(head) == '', 'PLANTED CONTROL: lapsed, absent or unreadable, it holds nothing back'


def test_the_seats_claims_are_read_from_the_forge_only_when_asked_and_once(monkeypatch: pytest.MonkeyPatch) -> None:
    until = datetime.now(UTC) + timedelta(hours=9)
    record = render(Allocation(None, {}, claims=parse_claims(['v1=pr/x']), claims_until=until)).encode()
    asked: list[str] = []
    monkeypatch.setattr(forgeaffinity, 'read_named', lambda _client, name: asked.append(name) or record)
    outside = forgeaffinity.outside_claims(lambda: cast('Client', None), 'v1', 'o/r')
    assert asked == []
    assert outside('pr/x') == ''
    assert outside('integrate/main').startswith(HELD)
    assert len(asked) == 1

    def unanswered(_client: object, _name: str) -> bytes:
        msg = 'the forge does not answer'
        raise OSError(msg)

    monkeypatch.setattr(forgeaffinity, 'read_named', unanswered)
    unread = forgeaffinity.outside_claims(lambda: cast('Client', None), 'v1', 'o/r')
    assert unread('integrate/main') == '', 'PLANTED CONTROL: an unread record narrows nothing'


def test_a_held_part_names_the_key_that_holds_it_and_none_starts_nothing() -> None:
    """A key may name one repo, whatever its owner or case on the forge; ``none`` holds every branch of it."""
    until = NOW + timedelta(hours=9)
    claims = parse_claims(['v1/repo-a=none', '/repo-b=pr/x', 'v2=integrate/main'])
    record = render(Allocation(None, {}, claims=claims, claims_until=until))
    tip = _part('a' * 40, age_min=1)
    end = until.isoformat()
    assert holds(record, 'v1', 'o/Repo-A', NOW)(tip) == f'{HELD} v1/repo-a to no branch until {end} ({tip.ref})'
    assert holds(record, 'v1', 'o/repo-b', NOW)(tip) == f'{HELD} */repo-b to pr/x until {end} ({tip.ref})'
    assert holds(record, 'v2', 'o/repo-b', NOW)(tip) == '', 'the account key is more specific than */REPO'
    assert holds(record, 'v1', 'o/repo-c', NOW)(tip) == '', 'PLANTED CONTROL: a repo no key names is free'


def test_the_retired_claims_key_is_refused_naming_the_verb(tmp_path: Path) -> None:
    path = tmp_path / 'config.toml'
    good = spec.render(spec.Deployment('h', '/scratch/h', '3.13', (spec.Repo('r', 'https://f.example/o/r', 'main'),)))
    path.write_text(good.replace('ref = "main"', 'ref = "main", claims = "integration"'), encoding='utf-8')
    with pytest.raises(ValueError, match='allocate --until <utc> --claims') as refused:
        spec.load(path)
    assert '[<account>][/<repo>]=<branch>|#<PR>|none' in str(refused.value)

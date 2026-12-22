"""HPC ACCOUNT AFFINITY (user ruling 2026-10-30): verify accounts claim a verify part; research never borrows it."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from lab_commons.compute.model import INTEGRATION, REQUEST, Candidate
from lab_commons.hpc.affinity import READER
from lab_commons.hpc.grants import Affinity
from lab_commons.hpc.shell import FULL

from dev_lab.dev import forgeaffinity, forgehosts
from dev_lab.dev.forgeaffinity import (
    DEFERRED,
    HELD,
    NO_VERIFY_SEAT,
    ROOMIER,
    claims_of,
    covers,
    declared,
    deferral,
    defers,
    holds,
    roomier,
)
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.hpcaccount import spec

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

    PLANTED CONTROLS: like room, no core left, a held tick, no quota read here, and a head this seat already runs.
    """
    part = _part('a' * 40, age_min=1)

    def leaves(card: HostCard, *, files: float | None = 300_000, runs: tuple[str, ...] = ()) -> str:
        return roomier([_roomy('ada/me', 1e9), card], me='ada/me', files=files, runs=runs, now=NOW)(part)

    assert leaves(_roomy('ada/other', 900_000)).startswith(ROOMIER)
    assert leaves(_roomy('ada/other', 500_000)) == ''
    assert leaves(_roomy('ada/other', 900_000, cpu=0)) == ''
    assert leaves(_roomy('ada/other', 900_000, held=True)) == ''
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


def test_a_seat_reads_its_claims_off_its_own_deploy_row(tmp_path: Path) -> None:
    """User ruling 2026-11-20: a returning verification account opens one repo's integration tip at a time."""
    rows = (
        spec.Repo('r', 'https://forge.example.org/o/r.git', 'main', claims='integration'),
        spec.Repo('q', 'https://forge.example.org/o/q', 'main', claims='none'),
        spec.Repo('s', 'https://forge.example.org/o/s', 'main'),
    )
    path = tmp_path / 'config.toml'
    path.write_text(spec.render(spec.Deployment('h', '/scratch/h', '3.13', rows)), encoding='utf-8')
    assert claims_of(path, 'https://forge.example.org/o/r') == 'integration'
    assert claims_of(path, 'https://forge.example.org/o/q.git') == 'none'
    assert claims_of(path, 'https://forge.example.org/o/s') == '', 'PLANTED CONTROL: undeclared claims everything'
    assert claims_of(tmp_path / 'absent.toml', 'https://forge.example.org/o/r') == '', 'a workstation has no [deploy]'


def test_claims_integration_holds_every_part_but_the_integration_tips() -> None:
    tip = _part('a' * 40, age_min=1)
    head = Candidate('o/r', 'pr/x', 'b' * 40, 'base', INTEGRATION, NOW, FULL)
    held = holds('integration', 'integrate/main')
    assert held(tip) == ''
    assert held(head).startswith(HELD)
    assert 'pr/x' in held(head)
    assert holds('none', 'integrate/main')(tip).startswith(HELD), 'none holds even the tip'
    assert holds('', 'integrate/main')(head) == '', 'PLANTED CONTROL: undeclared holds nothing'


def test_an_unknown_claims_value_is_refused_naming_the_choices(tmp_path: Path) -> None:
    path = tmp_path / 'config.toml'
    good = spec.render(spec.Deployment('h', '/scratch/h', '3.13', (spec.Repo('r', 'https://f.example/o/r', 'main'),)))
    path.write_text(good.replace('ref = "main"', 'ref = "main", claims = "tip"'), encoding='utf-8')
    with pytest.raises(ValueError, match='claims') as refused:
        spec.load(path)
    assert 'integration' in str(refused.value)

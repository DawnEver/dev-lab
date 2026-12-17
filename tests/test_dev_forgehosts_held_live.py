"""A held tick's card stays live while cron keeps finding the serve alive; a silent host still goes stale."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from dev_lab.dev import forgehosts
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgetry import room
from dev_lab.dev.roles import Roles

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
TICKED = (NOW - timedelta(hours=4)).isoformat()  # the serve's own card: published as it started, hours ago


def _held(seen: datetime) -> HostCard:
    since = (NOW - timedelta(hours=4)).isoformat()
    return HostCard(
        'c/a', 'u', 'linux', TICKED, held={'pid': 7, 'since': since, 'phase': 'serving r', 'seen': seen.isoformat()}
    )


def test_a_held_card_seen_by_the_last_cron_tick_is_live() -> None:
    """Measured 2026-12-03: two live serves read stale and ``forge try`` refused. PLANTED CONTROL: a silent host."""
    assert not _held(NOW - timedelta(minutes=4)).stale(NOW)
    assert _held(NOW - timedelta(minutes=30)).stale(NOW), 'cron stopped seeing the holder: stale'
    assert HostCard('c/b', 'u', 'linux', TICKED).stale(NOW), 'no tick at all: stale'


def test_a_card_live_only_through_its_held_tick_is_held_only() -> None:
    """Its own ``ticked`` past STALE_TICKS, a cron tick saw the holder 4 min ago. PLANTED CONTROLS: fresh, silent."""
    assert _held(NOW - timedelta(minutes=4)).held_only(NOW)
    assert not HostCard('c/a', 'u', 'linux', NOW.isoformat()).held_only(NOW), 'its own tick is fresh'
    assert not _held(NOW - timedelta(minutes=30)).held_only(NOW), 'stale, not held-only'


def test_staleness_names_age_last_tick_and_holder() -> None:
    cause = _held(NOW - timedelta(minutes=30)).staleness(NOW)
    assert 'silent 30 min > 3 ticks of 300 s' in cause
    assert f'ticked {TICKED}' in cause
    assert 'held by pid 7' in cause
    assert _held(NOW).staleness(NOW) == ''


def test_try_refusal_says_why_a_card_is_stale() -> None:
    declared = SimpleNamespace(cpu=1.0, mem=1e9, needs=(), name='t')
    fits, why = room([HostCard('c/b', 'u', 'linux', TICKED)], declared, NOW, roles=Roles({}))  # type: ignore[arg-type]
    assert fits == []
    assert why == [f'c/b: card stale: {HostCard("c/b", "u", "linux", TICKED).staleness(NOW)}']
    assert 'silent 240 min' in why[0]


def test_mark_held_stamps_seen(monkeypatch) -> None:
    card = HostCard('c/a', 'u', 'linux', TICKED)
    published: list[HostCard] = []
    monkeypatch.setattr(forgehosts, 'read_cards', lambda _c: (card,))
    monkeypatch.setattr(forgehosts, 'publish', lambda _c, one: published.append(one) or 'edited')
    assert forgehosts.mark_held(None, 'c/a', {'pid': 7, 'since': TICKED, 'phase': 'p'}, now=NOW) == 'edited'  # type: ignore[arg-type]
    assert published[0].held['seen'] == NOW.isoformat()
    assert published[0].ticked == TICKED
    assert not published[0].stale(NOW + timedelta(minutes=5))

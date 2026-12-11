"""A DARK FLEET REACHES A HUMAN: every host of a platform stale, or a tick that serves nothing, alarms once per episode.

Ada 2026-10-25..27: every host ticked with every repo unserved in each account, ``forge queue`` printed STALE per host,
and no alarm reached anyone for two days.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from lab_commons.config import CONFIG_ENV

from dev_lab.dev.forgealarm import FLEET, Alarm
from dev_lab.dev.forgefleet import dark_platforms, dark_resources, serve_off, watch
from dev_lab.dev.forgehosts import HostCard
from dev_lab.supervise.alertlevel import FLEET_DARK

NOW = datetime(2026, 10, 27, 12, tzinfo=UTC)
REPO = 'https://f/o/r.git'


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'config.toml'))


def _card(host: str, platform: str, *, age_min: float, tools: tuple[str, ...] = ()) -> HostCard:
    ticked = (NOW - timedelta(minutes=age_min)).isoformat()
    return HostCard(host, 'x', platform, ticked, tools={name: {'present': True} for name in tools})


def test_a_resource_is_dark_when_every_host_providing_it_is_stale() -> None:
    """HOST1/HOST2 2026-10-28 read jmag=1 while stale: that is NO jmag supply. PLANTED CONTROL: one fresh provider."""
    cards = [_card('HOST1', 'windows', age_min=60, tools=('jmag',)), _card('box', 'windows', age_min=1)]
    assert dark_resources(cards, NOW) == {'jmag': ('HOST1',)}
    assert dark_platforms(cards, NOW) == {}, 'the platform is lit; the resource is still dark'
    assert dark_resources([*cards, _card('G', 'windows', age_min=1, tools=('jmag',))], NOW) == {}


def test_a_dark_resource_alarms_once_per_episode() -> None:
    raised: list[Alarm] = []
    cards = [_card('HOST1', 'windows', age_min=60, tools=('jmag',)), _card('box', 'windows', age_min=1)]
    watch(cards, NOW, alarm=raised.append, repo=REPO)
    watch(cards, NOW, alarm=raised.append, repo=REPO)
    raised = [a for a in raised if a.kind == FLEET]
    assert [(a.kind, a.about) for a in raised] == [(FLEET, 'jmag')]
    assert 'no host supplies jmag' in raised[0].subject


def test_a_platform_is_dark_only_when_every_host_of_it_is_stale() -> None:
    cards = [_card('ada-a', 'linux', age_min=60), _card('ada-b', 'linux', age_min=60)]
    cards.append(_card('box', 'windows', age_min=1))
    assert dark_platforms(cards, NOW) == {'linux': ('ada-a', 'ada-b')}
    cards.append(_card('ada-c', 'linux', age_min=1))
    assert dark_platforms(cards, NOW) == {}


def test_a_dark_platform_is_read_every_tick_as_a_condition_and_its_recovery_too() -> None:
    """The router pages it once after an hour and once on recovery (test_supervise_alertlevel); here: the readings."""
    raised: list[Alarm] = []
    dark = [_card('ada-a', 'linux', age_min=60)]
    watch(dark, NOW, alarm=raised.append, repo=REPO)
    watch(dark, NOW, alarm=raised.append, repo=REPO)
    assert [(a.kind, a.about, a.cleared) for a in raised] == [(FLEET_DARK, 'linux', False)] * 2
    assert 'ada-a' in raised[0].body
    watch([_card('ada-a', 'linux', age_min=1)], NOW, alarm=raised.append, repo=REPO)  # a host ticks again
    assert (raised[-1].kind, raised[-1].cleared) == (FLEET_DARK, True)


def test_a_tick_whose_every_repo_is_serve_false_alarms_loudly_once_and_a_serving_tick_clears_it(capsys) -> None:
    raised: list[Alarm] = []
    assert serve_off({'dev-lab': False, 'consumer-a': False}, 'alice', alarm=raised.append, repo=REPO)
    assert serve_off({'dev-lab': False, 'consumer-a': False}, 'alice', alarm=raised.append, repo=REPO)
    assert [(a.kind, a.about) for a in raised] == [(FLEET, 'serve-off:alice')]
    assert 'serves nothing' in capsys.readouterr().err
    assert not serve_off({'dev-lab': False, 'consumer-a': True}, 'alice', alarm=raised.append, repo=REPO)
    serve_off({'dev-lab': False}, 'alice', alarm=raised.append, repo=REPO)
    assert len(raised) == 2

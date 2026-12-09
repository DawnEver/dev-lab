"""A DEAD SERVER SUPERVISOR IS SOUNDED FROM ANOTHER HOST, once per episode, and once more when it recovers.

MEASURED 2026-12-07: forge-a1's supervisor stopped cycling 2026-11-26 18:47, right after its own dev-lab upgrade, and
its card said STALE for 10.8 days to nobody -- only a reader of ``opsserver all card`` saw it.

PLANTED CONTROL: a fresh card raises nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from lab_commons.config import CONFIG_ENV

from dev_lab.dev.forgealarm import FLEET, Alarm
from dev_lab.dev.forgefleet import watch_servers
from dev_lab.ops.installunits import SUPERVISE

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
REPO = 'https://f/o/r.git'
URL = 'https://forge-a1.example.org/dev-lab/status.json'
FILE = {
    'server': [
        {'name': 'forge-a1', 'target': 'ops@forge-a1.example.org', 'status': URL},
        {'name': 'mirror', 'target': 'ops@mirror.example.org'},  # declares no card: not watched
    ]
}


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'config.toml'))


def _card(age: timedelta) -> dict[str, object]:
    return {
        'schema': 1,
        'at': (NOW - age).isoformat(),
        'interval_s': 300,
        'status': 'degraded',
        'dev_lab': 'd3f10b39',
        'last_error': {'at': '2026-11-26T18:46:00+00:00', 'source': 'gitea', 'message': 'gitea.service memory refault'},
        'upgrade': {'from': '15ce72ae', 'to': 'd3f10b39', 'result': 'installed'},
    }


def _watch(raised: list[Alarm], answer: tuple[int, object, str], said: list[str] | None = None) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> tuple[int, object, str]:
        fetched.append(url)
        return answer

    watch_servers(FILE, NOW, alarm=raised.append, repo=REPO, say=(said if said is not None else []).append, fetch=fetch)
    assert fetched == [URL], 'only a server declaring a status card is read'


def test_a_stale_card_alarms_once_naming_the_server_last_cycle_last_event_and_door() -> None:
    raised: list[Alarm] = []
    stale = (200, _card(timedelta(days=10)), '')
    _watch(raised, stale)
    _watch(raised, stale)
    assert [(a.kind, a.about) for a in raised] == [(FLEET, 'supervisor:forge-a1')]
    body = raised[0].body
    assert 'forge-a1' in raised[0].subject
    assert (NOW - timedelta(days=10)).isoformat() in raised[0].subject
    assert 'gitea.service memory refault' in body
    assert 'sshhold open ops@forge-a1.example.org' in body
    assert f'opsserver forge-a1 restart {SUPERVISE}' in body


def test_a_recovered_supervisor_is_said_once_and_a_new_death_alarms_again() -> None:
    raised: list[Alarm] = []
    _watch(raised, (200, _card(timedelta(days=10)), ''))
    _watch(raised, (200, _card(timedelta(minutes=1)), ''))
    _watch(raised, (200, _card(timedelta(minutes=1)), ''))
    assert [a.about for a in raised] == ['supervisor:forge-a1', 'supervisor-back:forge-a1']
    assert 'cycles again' in raised[1].subject
    _watch(raised, (200, _card(timedelta(hours=1)), ''))
    assert len(raised) == 3


def test_an_unreadable_card_is_said_and_neither_opens_nor_closes_an_episode() -> None:
    raised: list[Alarm] = []
    said: list[str] = []
    _watch(raised, (200, _card(timedelta(days=10)), ''))
    _watch(raised, (0, None, 'timed out'), said)
    assert 'forge-a1' in said[0]
    assert 'timed out' in said[0]
    _watch(raised, (200, _card(timedelta(days=10)), ''))
    assert len(raised) == 1, 'the episode stood open across the unread tick'


def test_a_fresh_card_raises_nothing() -> None:
    """The PLANTED CONTROL."""
    raised: list[Alarm] = []
    _watch(raised, (200, _card(timedelta(minutes=4)), ''))
    assert raised == []

"""``Rounds`` -- the host card is published after EVERY round, and a serve stopped at its wall alarms on it first.

MEASURED 2026-12-04 (Ada verification seat): every tick ended "tick: ended at its wall after 2400 s doing serving
<repo>". The full card was published only after the rounds, a point a tick killed at its wall never
reached: the card's tick time froze, ``forge queue`` read the host as dead and no alarm surfaced for 11 h.
PLANTED CONTROL: a tick whose rounds end normally publishes one card per round and raises no wall alarm.
"""

from __future__ import annotations

import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_lab.dev import forgerounds, tickholder
from dev_lab.dev.forgealarm import WALL, Alarm
from dev_lab.dev.hpcaccount.tickwall import GRACE_S

if TYPE_CHECKING:
    from lab_commons.compute.model import Supply

REPO = 'https://f/o/r.git'


def _rounds(alarms: list[Alarm]) -> forgerounds.Rounds:
    return forgerounds.Rounds(
        Path(), REPO, alarms.append, [], slurm=None, say=lambda _line: None,
        sized=lambda _needs: pytest.fail('no run is sized'), supplied=lambda _held: cast('Supply', None),
        holding=lambda: (), ticking={}, carding={'alarms': alarms}, produce=lambda *_a, **_k: pytest.fail('none'),
    )  # fmt: skip


def _report() -> SimpleNamespace:
    return SimpleNamespace(queue=(), artifacts='', lines=(), claimed=())


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    monkeypatch.setattr(forgerounds, 'publish_card', lambda *_a, **kwargs: cards.append(dict(kwargs)))
    monkeypatch.setattr(forgerounds, 'fleet_watch', lambda *_a, **_k: None)
    return cards


def _terminated(*_a: object, **_k: object) -> None:
    raise SystemExit(143)  # SIGTERM from the tick at its wall, as forgeservesteps._terminated raises it


def _holder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, wall_s: float, ago_s: float) -> None:
    record = tmp_path / 'serve.lock.holder'
    since = (datetime.now(UTC) - timedelta(seconds=ago_s)).isoformat()
    tickholder.write(record, tickholder.Holder(os.getpid(), None, since, wall_s, REPO, phase='serving the repo'))
    monkeypatch.setenv(tickholder.ENV, str(record))


def test_a_round_overrunning_the_wall_leaves_a_fresh_card_with_the_wall_alarm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, published: list[dict[str, Any]]
) -> None:
    _holder(tmp_path, monkeypatch, wall_s=2400.0, ago_s=2401.0)
    alarms: list[Alarm] = []

    monkeypatch.setattr(forgerounds, '_tick', _terminated)
    with pytest.raises(SystemExit):
        _rounds(alarms).serve(60.0)
    assert len(published) == 1, 'the walled serve still publishes its card, once'
    walled = [one for one in alarms if one.kind == WALL]
    assert len(walled) == 1
    assert walled[0].subject == 'tick ended at its wall in phase round 1: claiming'
    assert walled[0] in published[-1]['alarms'], 'the alarm is on the card it published'


def test_a_stop_before_the_wall_is_named_a_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, published: list[dict[str, Any]]
) -> None:
    _holder(tmp_path, monkeypatch, wall_s=2400.0, ago_s=10.0)
    alarms: list[Alarm] = []
    monkeypatch.setattr(forgerounds, '_tick', _terminated)
    with pytest.raises(SystemExit):
        _rounds(alarms).serve(60.0)
    assert [one.subject for one in alarms] == ['tick stopped in phase round 1: claiming']
    assert len(published) == 1


@pytest.mark.usefixtures('published')
def test_the_wall_card_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _holder(tmp_path, monkeypatch, wall_s=1.0, ago_s=5.0)
    release = threading.Event()
    monkeypatch.setattr(forgerounds, 'publish_card', lambda *_a, **_k: release.wait(5.0))
    monkeypatch.setattr(forgerounds, 'WALL_CARD_S', 0.05)
    monkeypatch.setattr(forgerounds, '_tick', _terminated)
    began = datetime.now(UTC)
    with pytest.raises(SystemExit):
        _rounds([]).serve(60.0)
    release.set()
    assert datetime.now(UTC) - began < timedelta(seconds=2), 'a hung forge never holds the serve past its grace'
    assert forgerounds.WALL_CARD_S < GRACE_S, 'the card fits inside the grace the tick gives a stopping serve'


def test_control_a_normal_tick_publishes_one_card_per_round_and_no_wall_alarm(
    monkeypatch: pytest.MonkeyPatch, published: list[dict[str, Any]]
) -> None:
    alarms: list[Alarm] = []
    monkeypatch.setattr(forgerounds, '_tick', lambda *_a, **_k: _report())
    rounds, produced = _rounds(alarms).serve(60.0)
    assert (len(rounds), produced) == (1, [])
    assert len(published) == 1, 'one round, one card'
    assert not alarms

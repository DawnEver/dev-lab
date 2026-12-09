"""A kit lagging integration past the window is SAID: at session start, on the hearer's tick, in ``forgefeed status``.

INCIDENT 2026-12-07: a box's hearer was dead for 589000 s because its kit predated that day's fixes, and only a
person noticed. The lag is the one :func:`dev_lab.dev.venvfollow.behind_notice` reads, aged against
:data:`dev_lab.dev.venvfollow.LAG_WINDOW_S`; the door is the follow.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from lab_commons import launch

from dev_lab.dev import forgefeed, forgefeedstatus, venvfollow
from dev_lab.dev.lockpins import Installed

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

OLD, NEW = 'a' * 40, 'b' * 40


def _lock(pin: str) -> str:
    return f'[[package]]\nname = "dev-lab"\nsource = {{ git = "https://forge.example/o/dev-lab?rev=x#{pin}" }}\n'


def _git(root: Path, *args: str) -> None:
    launch.run(['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@x', *args], check=True,
               capture_output=True)  # fmt: skip


def _fetched_new_pin(tmp_path: Path) -> Path:
    """A clone whose last fetch of ``origin/main`` pins NEW while the installed kit is OLD."""
    upstream, clone = tmp_path / 'upstream', tmp_path / 'clone'
    launch.run(['git', 'init', '-q', '-b', 'main', str(upstream)], check=True)
    (upstream / 'uv.lock').write_text(_lock(OLD), encoding='utf-8')
    _git(upstream, 'add', 'uv.lock')
    _git(upstream, 'commit', '-qm', 'pin old')
    launch.run(['git', 'clone', '-q', str(upstream), str(clone)], check=True)
    (upstream / 'uv.lock').write_text(_lock(NEW), encoding='utf-8')
    _git(upstream, 'commit', '-qam', 'pin new')
    _git(clone, 'fetch', '-q')
    return clone


def test_a_fresh_lag_is_left_to_the_follow_and_an_old_one_is_said_with_the_follow_door(tmp_path: Path) -> None:
    clone = _fetched_new_pin(tmp_path)
    kit = (Installed('dev-lab', OLD),)
    assert venvfollow.kit_lag(clone, now=time.time(), installed=kit) is None, 'inside the window: a follow is due'
    later = time.time() + 2 * venvfollow.LAG_WINDOW_S
    said = venvfollow.kit_lag(clone, now=later, installed=kit)
    assert said is not None
    assert '\n' not in said
    assert 'KIT LAGS for 2.0 h' in said
    assert f'dev-lab {OLD[:10]} is not {NEW[:10]}' in said
    assert f'-m dev_lab.dev.venvfollow --root {clone.as_posix()}' in said


def test_a_current_kit_is_never_said(tmp_path: Path) -> None:
    clone = _fetched_new_pin(tmp_path)
    _git(clone, 'merge', '-q', '--ff-only', 'origin/main')
    later = time.time() + 10 * venvfollow.LAG_WINDOW_S
    assert venvfollow.kit_lag(clone, now=later, installed=(Installed('dev-lab', NEW),)) is None


def test_session_start_says_the_aged_lag_in_place_of_the_plain_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(venvfollow, 'kit_lag', lambda root, **_k: f'KIT LAGS at {root.name}')
    monkeypatch.setattr(venvfollow, 'behind_notice', lambda _root: 'BEHIND: plain')
    monkeypatch.setattr(venvfollow.venvcurrent, 'interpreterless', lambda _root: '')
    venvfollow._session_notices(tmp_path)
    said = capsys.readouterr().out
    assert f'KIT LAGS at {tmp_path.name}' in said
    assert 'BEHIND: plain' not in said, 'one line, never two'


def test_status_calls_a_hearer_without_a_tick_past_the_watchdog_dead_and_names_its_kit_lag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_000_000.0
    forgefeedstatus.beat_path().parent.mkdir(parents=True, exist_ok=True)
    forgefeedstatus.beat_path().write_text(json.dumps({'at': now - 589000}), encoding='utf-8')
    monkeypatch.setattr(forgefeedstatus, 'tool_kit_lag', lambda _now: 'KIT LAGS for 163.6 h ... venvfollow --root T')
    said = forgefeedstatus.status(None, clients=lambda _f: None, forges=[], pending=lambda _s: [], now=now)  # type: ignore[arg-type]
    head = said[0]
    assert head.startswith('hearer: DEAD -- last tick 589000 s ago')
    assert 'forgefeed start' in head
    assert said[1] == 'hearer kit: KIT LAGS for 163.6 h ... venvfollow --root T'


def test_a_recent_tick_of_a_gone_hearer_is_not_running_not_dead() -> None:
    now = 1_000_000.0
    forgefeedstatus.beat_path().parent.mkdir(parents=True, exist_ok=True)
    forgefeedstatus.beat_path().write_text(json.dumps({'at': now - 60}), encoding='utf-8')
    said = forgefeedstatus.status(None, clients=lambda _f: None, forges=[], pending=lambda _s: [], now=now)  # type: ignore[arg-type]
    assert said[0].startswith('hearer: NOT running')


def test_no_tool_checkout_declared_means_no_lag_line() -> None:
    assert forgefeedstatus.tool_kit_lag(time.time()) == ''


def test_the_hearer_tick_records_and_says_its_kit_lag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(forgefeed, '_forges', list)
    monkeypatch.setattr(forgefeed, 'tool_kit_lag', lambda _now: 'KIT LAGS for 2.0 h: x. Follow it: y')
    forgefeed.poll_once(clients=lambda _f: None, now=100.0)  # type: ignore[arg-type]
    beat = json.loads(forgefeedstatus.beat_path().read_text(encoding='utf-8'))
    assert beat['kit_lag'] == 'KIT LAGS for 2.0 h: x. Follow it: y'
    assert 'the hearer kit lags -- KIT LAGS' in capsys.readouterr().err

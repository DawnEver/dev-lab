"""The hearer follows integration by itself and yields once its kit moved (2026-12-31: four machines a day behind)."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from dev_lab.dev import _forgefeed_follow
from dev_lab.dev.forgefeedstatus import NoStableInterpreter


@pytest.fixture
def kit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, object]:
    started: list[list[str]] = []
    held: dict[str, object] = {'tree': 'a' * 40, 'stale': None, 'now': 0.0, 'started': started}

    def detach(_root: Path, args: list[str], *, python: Path) -> None:
        assert python == tmp_path / 'python'
        started.append(args)

    monkeypatch.setattr(_forgefeed_follow, 'stable_python', lambda: (tmp_path, tmp_path / 'python'))
    monkeypatch.setattr(_forgefeed_follow, 'git_out', lambda _root, *_args: f'{held["tree"]}\n')
    monkeypatch.setattr(_forgefeed_follow, 'stale', lambda _root: held['stale'])
    monkeypatch.setattr(_forgefeed_follow.time, 'monotonic', lambda: held['now'])
    monkeypatch.setattr(_forgefeed_follow, 'detach_argv', detach)
    monkeypatch.setattr(_forgefeed_follow, 'hosts_clone', lambda: held.get('clone'))
    return held


def test_the_follow_is_started_each_period_and_not_between(kit: dict[str, object], tmp_path: Path) -> None:
    follow = _forgefeed_follow.Follow()
    assert not follow.tick()
    kit['now'] = _forgefeed_follow.EVERY_S
    assert follow.tick()
    assert not follow.tick()
    assert kit['started'] == [['-m', 'dev_lab.dev.venvfollow', '--root', str(tmp_path)]]


def test_the_hosts_config_clone_follows_beside_the_kit(kit: dict[str, object], tmp_path: Path) -> None:
    """Live 2027-01-01: two machines read a cluster's setup from a clone nine commits old.

    PLANTED CONTROL: a clone the machine file names and the disk lacks is not followed.
    """
    (tmp_path / 'hosts').mkdir()
    for clone, roots in (('hosts', [tmp_path, tmp_path / 'hosts']), ('gone', [tmp_path])):
        kit['clone'] = tmp_path / clone
        follow = _forgefeed_follow.Follow()
        kit['now'] = float(str(kit['now'])) + _forgefeed_follow.EVERY_S
        assert follow.tick()
        started = cast('list[list[str]]', kit['started'])
        assert started == [['-m', 'dev_lab.dev.venvfollow', '--root', str(root)] for root in roots]
        started.clear()


def test_a_hearer_yields_once_its_kit_moved_and_its_environment_followed(kit: dict[str, object]) -> None:
    """PLANTED CONTROL: an unmoved kit, and one whose environment is still behind, keep their hearer."""
    follow = _forgefeed_follow.Follow()
    assert follow.moved() == ''
    kit.update(tree='b' * 40, stale='new-key')
    assert follow.moved() == ''
    kit['stale'] = None
    assert 'moved from aaaaaaaaaaaa to bbbbbbbbbbbb' in follow.moved()


def test_a_machine_without_a_tool_checkout_follows_nothing(
    kit: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    def none() -> tuple[Path, Path]:
        raise NoStableInterpreter

    monkeypatch.setattr(_forgefeed_follow, 'stable_python', none)
    follow = _forgefeed_follow.Follow()
    kit['now'] = _forgefeed_follow.EVERY_S
    assert not follow.tick()
    assert follow.moved() == ''
    assert kit['started'] == []

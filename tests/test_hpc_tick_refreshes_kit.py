"""D213 (option A): every account tick refreshes the dev-lab KIT checkout, served or not, wherever dev-lab is hosted.

The kit is refreshed (never served) through the same refresh a ticked repo gets; a failure is named in the tick log
with its UTC time (the line ``look kit`` reads: the log carries no other clock).
PLANTED CONTROL: a tick already naming the kit refreshes it once, through its own tick.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dev_lab.dev.hpcaccount import tick
from dev_lab.dev.hpcaccount.spec import KIT, Repo


def _fake(monkeypatch: pytest.MonkeyPatch, why: str = '') -> list[str]:
    refreshed: list[str] = []
    monkeypatch.setattr(tick, '_declared', lambda name, _path: (object(), Repo(name, f'https://x/{name}', 'main')))

    def refresh(_step: object, _spec: object, _home: Path, repo: Repo, _submit: object) -> str:
        refreshed.append(repo.name)
        return why

    monkeypatch.setattr(tick, '_refresh', refresh)
    return refreshed


def test_a_tick_not_naming_the_kit_refreshes_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    refreshed = _fake(monkeypatch)
    assert tick.refresh_kit(['served-repo'], home=tmp_path, config=tmp_path / 'm.toml') == 0
    assert refreshed == [KIT]


def test_a_failed_kit_refresh_is_named_in_the_tick_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake(monkeypatch, why='its checkout update exited 1')
    assert tick.refresh_kit(['served-repo'], home=tmp_path, config=tmp_path / 'm.toml') == 2
    err = capsys.readouterr().err
    assert f'kit {KIT} not refreshed' in err
    assert 'its checkout update exited 1' in err
    assert re.search(rf'\[tick\] kit {KIT} not refreshed this tick at \d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\dZ: ', err), err


def test_an_undeclared_kit_is_named_with_its_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tick, '_declared', lambda name, _path: f'{name} is not a served repo')
    assert tick.refresh_kit(['served-repo'], home=tmp_path, config=tmp_path / 'm.toml') == 2
    err = capsys.readouterr().err
    assert re.search(rf'kit {KIT} not refreshed this tick at \S+Z: {KIT} is not a served repo', err), err


def test_planted_control_a_tick_naming_the_kit_leaves_it_to_its_own_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refreshed = _fake(monkeypatch)
    assert tick.refresh_kit([KIT, 'served-repo'], home=tmp_path, config=tmp_path / 'm.toml') == 0
    assert refreshed == []

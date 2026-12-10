"""A retired key in the LIVE file never locks the host out of the door that lands its migration.

Measured 2026-12-10: a host upgraded past the retirement of ``[ops.breakglass] repos`` still held it in its live
file, and ``config apply`` -- the one door that replaces that file -- loaded it first and refused, as did the
``--subject`` a consent preflight derives. The verbs of :data:`~dev_lab.ops.configretired.PAST_RETIRED` load the live
file past its retired keys, each warned "pending config apply"; every other verb and every candidate still refuse,
naming ``config apply`` as the door.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _ops_fixtures import config

from dev_lab.ops import configverbs, upgrade, upgradefollow
from dev_lab.ops.__main__ import main
from dev_lab.ops.configdoor import digest

_UPGRADE = '[ops.upgrade]\nsource = "https://github.com/owner/dev-lab.git"\n'
_TIP = 'a' * 40
_RETIRED = 'repos = ["https://gitea.example/owner/alpha.git"]\n'


def _host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """The live file holding the retired key, and the reviewed candidate without it."""
    monkeypatch.setattr('dev_lab.ops.config._is_root', lambda: False)
    monkeypatch.setattr(upgrade, 'checks', lambda _config: {})
    live = config(tmp_path, [], extra=_UPGRADE).path
    clean = live.read_text(encoding='utf-8')
    candidate = tmp_path / 'candidate.toml'
    candidate.write_text(clean, encoding='utf-8')
    live.write_text(clean.replace('[ops.breakglass]\n', f'[ops.breakglass]\n{_RETIRED}', 1), encoding='utf-8')
    return live, candidate


def test_config_apply_replaces_a_live_file_holding_a_retired_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, candidate = _host(tmp_path, monkeypatch)
    monkeypatch.setattr(configverbs, '_rendered', lambda _render, **_: 0)
    assert main(['--config', str(live), 'config', 'apply', '--from', str(candidate)]) == 0
    assert 'pending config apply' in capsys.readouterr().err
    assert _RETIRED not in live.read_text(encoding='utf-8')


def test_the_subject_derives_past_a_retired_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, candidate = _host(tmp_path, monkeypatch)
    assert main(['--config', str(live), 'config', 'apply', '--from', str(candidate), '--subject']) == 0
    assert digest(candidate.read_text(encoding='utf-8')) in capsys.readouterr().out


def test_consent_ready_loads_past_a_retired_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, _ = _host(tmp_path, monkeypatch)
    assert main(['--config', str(live), 'consent', 'ready']) == 0
    assert 'pending config apply' in capsys.readouterr().err


def test_any_other_verb_still_refuses_naming_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, _ = _host(tmp_path, monkeypatch)
    assert main(['--config', str(live), 'relock']) == 2
    said = capsys.readouterr().err
    assert '[ops.breakglass] repos is retired' in said
    assert 'config apply' in said


def test_a_candidate_holding_a_retired_key_is_still_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, candidate = _host(tmp_path, monkeypatch)
    candidate.write_text(live.read_text(encoding='utf-8'), encoding='utf-8')
    live.write_text(live.read_text(encoding='utf-8').replace(_RETIRED, ''), encoding='utf-8')
    assert main(['--config', str(live), 'config', 'apply', '--from', str(candidate)]) == 2
    assert '[ops.breakglass] repos is retired' in capsys.readouterr().err
    assert _RETIRED not in live.read_text(encoding='utf-8')


def test_upgrade_subject_reads_the_tip_past_a_retired_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, _ = _host(tmp_path, monkeypatch)
    monkeypatch.setattr(upgrade, 'subject', lambda _config: _TIP)
    assert main(['--config', str(live), 'upgrade', '--subject']) == 0
    said = capsys.readouterr()
    assert _TIP in said.out
    assert 'pending config apply' in said.err


def test_upgrade_follow_reaches_its_install_past_a_retired_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, _ = _host(tmp_path, monkeypatch)
    followed: list[object] = []
    monkeypatch.setattr(upgradefollow, 'follow', lambda config, **_: followed.append(config) or (0, 'installed'))
    assert main(['--config', str(live), 'upgrade', '--follow']) == 0
    assert followed
    assert 'pending config apply' in capsys.readouterr().err

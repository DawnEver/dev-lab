"""An ephemeral box ([dev] persist) derives its tool homes under the persisted root and rebuilds the rest."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from dev_lab.dev import devdeclared, ephemeralbox


def _live(root: Path) -> dict[str, object]:
    return {'devhost': {'persist': str(root)}}


def test_every_tool_home_derives_under_the_persisted_root(tmp_path: Path) -> None:
    env = devdeclared.uv_env({'PATH': 'base'}, door='t', live=_live(tmp_path))
    assert env['UV_CACHE_DIR'] == str(tmp_path / 'uv-cache')
    assert env['UV_PYTHON_INSTALL_DIR'] == str(tmp_path / 'uv-python')
    assert env['RUSTUP_HOME'] == str(tmp_path / 'rustup')
    assert env['CARGO_HOME'] == str(tmp_path / 'cargo')
    assert env['PATH'].startswith(str(tmp_path / 'cargo' / 'bin'))


def test_a_declared_uv_cache_still_wins_and_no_persist_changes_nothing(tmp_path: Path) -> None:
    live = {'devhost': {'persist': str(tmp_path), 'uv_cache': str(tmp_path / 'mine')}}
    assert devdeclared.uv_env({}, door='t', live=live)['UV_CACHE_DIR'] == str(tmp_path / 'mine')
    assert devdeclared.persisted_env({'A': '1'}, door='t', live={}) == {'A': '1'}


def test_gaps_name_a_lost_venv_and_an_uninstalled_pinned_toolchain(tmp_path: Path) -> None:
    (tmp_path / 'rust-toolchain.toml').write_text('[toolchain]\nchannel = "1.90.0"\n', encoding='utf-8')
    env = {'RUSTUP_HOME': str(tmp_path / 'rustup')}
    assert ephemeralbox.gaps(tmp_path, env) == ['venv', 'rust']
    (tmp_path / 'rustup' / 'toolchains' / '1.90.0-x86_64-pc-windows-msvc').mkdir(parents=True)
    assert ephemeralbox.gaps(tmp_path, env) == ['venv']


def test_a_non_ephemeral_box_runs_nothing(tmp_path: Path) -> None:
    ran: list[object] = []
    said = ephemeralbox.session_start(tmp_path, {}, step=lambda *a: ran.append(a) or 0, say=lambda *a: ran.append(a))
    assert said == 0
    assert ran == []


def test_session_start_rebuilds_and_says_start_and_end(tmp_path: Path) -> None:
    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    steps: list[list[str]] = []
    said: list[str] = []
    refused: list[str | None] = []

    def step(argv: Sequence[str], cwd: Path, _env: Mapping[str, str], timeout: float) -> int:
        refused.append(ephemeralbox.refusal(cwd))  # a forge/ledger verb during the rebuild sees the ETA
        steps.append(list(argv))
        assert 0 < timeout <= ephemeralbox.BUDGET_S
        return 0

    ephemeralbox.session_start(checkout, _live(tmp_path), step=step, say=lambda _r, line: said.append(line))
    assert [argv[-2:] for argv in steps] == [['--bootstrap', str(checkout)]]
    assert refused[0] is not None
    assert 'ENV-REBUILDING' in refused[0]
    assert 'ETA' in refused[0]
    assert 'rebuilding venv' in said[0]
    assert 'rebuild ended: environment rebuilt' in said[1]
    assert ephemeralbox.refusal(checkout) is None  # the marker is gone once it ends


def test_a_failed_gap_is_said_and_an_expired_marker_is_ignored(tmp_path: Path) -> None:
    assert ephemeralbox.rebuild(tmp_path, ['venv'], {}, step=lambda *_: 1) == ['venv']
    marker = ephemeralbox.marker_of(tmp_path)
    marker.write_text(json.dumps({'eta': time.time() - 1, 'gaps': ['venv']}), encoding='utf-8')
    assert ephemeralbox.refusal(tmp_path) is None

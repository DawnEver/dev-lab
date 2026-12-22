"""Retention keeps only the DECLARED rust toolchains, uninstalled by rustup while the queue is idle (2026-12-01).

A cluster account held 135 k files in rustup toolchains no commit asked for; each is 45-65 k files.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_lab.dev import retentionrust
from dev_lab.dev.retentionplan import Plan, Policy, cluster_plan
from dev_lab.dev.retentionrust import RULE_REGISTRY

NOW = datetime(2026, 11, 14, 12, tzinfo=UTC)
OLD = (NOW - timedelta(days=3)).timestamp()
TRIPLE = 'x86_64-unknown-linux-gnu'


def _file(path: Path, text: str = 'x') -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    os.utime(path, (OLD, OLD))
    return path


def _toolchain(home: Path, name: str) -> Path:
    _file(home / '.rustup' / 'toolchains' / name / 'bin' / 'rustc')
    _file(home / '.rustup' / 'update-hashes' / name)
    os.utime(home / '.rustup' / 'toolchains' / name, (OLD, OLD))
    return home / '.rustup' / 'toolchains' / name


def _account(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / 'home'
    _file(home / '.rustup' / 'settings.toml', f'default_toolchain = "stable-{TRIPLE}"\n')
    for name in (f'stable-{TRIPLE}', f'1.83.0-{TRIPLE}', f'1.80.0-{TRIPLE}', f'nightly-2026-01-01-{TRIPLE}'):
        _toolchain(home, name)
    checkout = tmp_path / 'repos' / 'served'
    _file(checkout / 'rust-toolchain.toml', '[toolchain]\nchannel = "1.83.0"\n')
    return home, checkout


def _rule(plan: Plan, rule: str) -> set[str]:
    return {d.path.name for d in plan.doomed if d.rule == rule}


def _plan(home: Path, *checkouts: Path, live: set[str] = frozenset(), idle: bool = True) -> Plan:
    return cluster_plan(
        home,
        Policy(uv_prune=False),
        root=home / 'lab',
        now=NOW,
        live=live,
        repo='r',
        sources=(),
        checkouts=list(checkouts),
        idle=idle,
    )


def _uninstalled(plan: Plan) -> set[str]:
    rows = [argv for argv in plan.every if argv[1:3] == ('toolchain', 'uninstall')]
    assert all(argv[0] == '/bin/rustup' for argv in rows), "rustup's own door, never a bare rm"
    return {name for argv in rows for name in argv[3:]}


@pytest.fixture(autouse=True)
def _rustup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retentionrust.shutil, 'which', lambda name: f'/bin/{name}')


def test_only_the_declared_toolchain_stays_and_the_rest_are_uninstalled_by_rustup(tmp_path: Path) -> None:
    """Measured 2026-12-01: ~/.rustup still held 135 k files -- the default beside the declared pin."""
    home, checkout = _account(tmp_path)
    plan = _plan(home, checkout)
    assert _uninstalled(plan) == {f'stable-{TRIPLE}', f'1.80.0-{TRIPLE}', f'nightly-2026-01-01-{TRIPLE}'}
    assert f'1.83.0-{TRIPLE}' not in _uninstalled(plan), 'PLANTED CONTROL: the pin the checkout declares'
    assert not [d for d in plan.doomed if 'rustup' in d.path.parts], 'nothing under ~/.rustup is removed by hand'


def test_the_default_stays_while_a_served_rust_checkout_pins_nothing(tmp_path: Path) -> None:
    home, checkout = _account(tmp_path)
    unpinned = _file(tmp_path / 'repos' / 'plain' / 'rust' / 'Cargo.toml', '[workspace]\n').parent.parent
    assert f'stable-{TRIPLE}' not in _uninstalled(_plan(home, checkout, unpinned))
    python_only = _file(tmp_path / 'repos' / 'py' / 'pyproject.toml', '[project]\n').parent
    assert f'stable-{TRIPLE}' in _uninstalled(_plan(home, checkout, python_only)), 'PLANTED CONTROL: no Rust built'


def test_a_live_run_files_tree_keeps_its_own_pin(tmp_path: Path) -> None:
    home, checkout = _account(tmp_path)
    tree = home / 'lab' / 'runs' / 'abc123' / 'tree'
    _file(tree / 'rust-toolchain.toml', '[toolchain]\nchannel = "1.80.0"\n')
    gone = _uninstalled(_plan(home, checkout, live={'abc123'}))
    assert f'1.80.0-{TRIPLE}' not in gone
    assert f'nightly-2026-01-01-{TRIPLE}' in gone


def test_nothing_is_uninstalled_while_a_job_is_queued_or_running_and_the_plan_says_so(tmp_path: Path) -> None:
    home, checkout = _account(tmp_path)
    plan = _plan(home, checkout, idle=False)
    assert not _uninstalled(plan)
    assert any('no job of the account is queued or running' in note for note in plan.notes)


def test_an_unreadable_pin_uninstalls_nothing(tmp_path: Path) -> None:
    home, checkout = _account(tmp_path)
    assert not _uninstalled(_plan(home, checkout, tmp_path / 'repos' / 'missing'))


def test_extracted_sources_go_and_the_crate_cache_stays(tmp_path: Path) -> None:
    home, checkout = _account(tmp_path)
    src = home / '.cargo' / 'registry' / 'src' / 'index-1' / 'serde-1.0.0'
    _file(src / 'lib.rs')
    os.utime(src, (OLD, OLD))
    crate = _file(home / '.cargo' / 'registry' / 'cache' / 'index-1' / 'serde-1.0.0.crate')
    fresh = home / '.cargo' / 'registry' / 'src' / 'index-1' / 'being-built-0.1.0'
    _file(fresh / 'lib.rs')
    now = NOW.timestamp()
    os.utime(fresh, (now, now))
    plan = _plan(home, checkout)
    gone = {d.path for d in plan.doomed if d.rule == RULE_REGISTRY}
    assert gone == {src}
    assert all(d.path != crate for d in plan.doomed)
    busy = _plan(home, checkout, idle=False)
    assert not [d for d in busy.doomed if d.rule == RULE_REGISTRY], (
        'a running build reads sources of any age (2026-12-22)'
    )

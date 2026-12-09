"""Every uv this machine runs caches beside its venvs: a declared ``[dev] uv_cache``, else beside the dev-lab checkout.

A cache on another volume than the venvs makes uv copy every file (2026-12-05); the derived default puts it
on the checkouts' volume for every workstation at once, and a uv that still could not hardlink is named once.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import _dep_network, _retention_home, devdeclared, devhost, netverb, retentionplan
from dev_lab.dev.devdeclared import OWN_TABLE, UV_CACHE, UV_CACHE_ENV

FAMILY = '[dev]\nref = "integrate/main"\n'
HOST = '[dev]\nos = "windows"\n'


def _clone(root: Path, host: str = HOST) -> Path:
    (root / 'hosts').mkdir(parents=True)
    (root / 'family.toml').write_text(FAMILY, encoding='utf-8')
    (root / 'hosts' / 'ws.toml').write_text(host, encoding='utf-8')
    return root


class _Done:
    returncode = 0
    stdout = ''
    stderr = ''


def _uv_env(monkeypatch: pytest.MonkeyPatch, table: dict[str, Any], argv: list[str]) -> dict[str, str]:
    """The env the netverb door hands the uv (or other) command *argv*, on a machine whose ``[devhost]`` is *table*."""
    monkeypatch.setattr(devdeclared.machineconfig, 'machine', lambda: {OWN_TABLE: table})
    monkeypatch.delenv(UV_CACHE_ENV, raising=False)
    seen: list[dict[str, str]] = []

    def run(_command: list[str], *, env: dict[str, str], **_options: object) -> _Done:
        seen.append(env)
        return _Done()

    netverb.run_network_verb(argv, run=run, env={'PATH': 'p'})
    return seen[0]


def test_a_declared_cache_reaches_the_uv_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache = tmp_path / 'uv-cache'
    env = _uv_env(monkeypatch, {UV_CACHE: str(cache)}, ['uv', 'sync', '--frozen'])
    assert env[UV_CACHE_ENV] == str(cache)


def test_undeclared_and_no_checkout_leaves_the_cache_to_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _uv_env(monkeypatch, {}, ['uv', 'sync', '--frozen'])
    assert UV_CACHE_ENV not in env


def test_undeclared_derives_the_cache_beside_the_dev_lab_checkout(tmp_path: Path) -> None:
    live = {OWN_TABLE: {}, 'repos': {'dev-lab': str(tmp_path / 'dev-lab')}}
    env = devdeclared.uv_env({}, door='dep', live=live)
    assert env[UV_CACHE_ENV] == str(tmp_path / '.uv-cache')
    assert devdeclared.uv_cache(door='dep', live=live) == (tmp_path / '.uv-cache', False)


def test_a_declared_cache_wins_over_the_derived_one(tmp_path: Path) -> None:
    live = {OWN_TABLE: {UV_CACHE: str(tmp_path / 'declared')}, 'repos': {'dev-lab': str(tmp_path / 'dev-lab')}}
    env = devdeclared.uv_env({UV_CACHE_ENV: 'ambient'}, door='dep', live=live)
    assert env[UV_CACHE_ENV] == str(tmp_path / 'declared')


def test_the_derived_cache_never_overrides_an_hpc_accounts_exported_cache(tmp_path: Path) -> None:
    live = {'repos': {'dev-lab': str(tmp_path / 'dev-lab')}}
    env = devdeclared.uv_env({UV_CACHE_ENV: '/root/cache/uv'}, door='dep', live=live)
    assert env[UV_CACHE_ENV] == '/root/cache/uv'


def test_a_hardlink_fallback_is_named_once_with_cause_and_door(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(_dep_network, 'emit', lambda text, **_: said.append(text))
    monkeypatch.setattr(_dep_network, '_NOTICED', [])

    class _Warned(_Done):
        stdout = 'warning: Failed to hardlink files; falling back to full copy.\n'

    def run(_command: list[str], **_options: object) -> _Warned:
        return _Warned()

    for _ in range(2):
        _dep_network.run_change(
            ['uv', 'sync', '--frozen'], run=run, timeout=60, cwd=None, environment={UV_CACHE_ENV: 'C:/cache'}
        )
    notices = [text for text in said if 'UV-CACHE-OFF-VOLUME' in text]
    assert len(notices) == 1, said
    assert 'C:/cache' in notices[0]
    assert 'different filesystems' in notices[0]
    assert '[dev] uv_cache' in notices[0]


def test_no_notice_without_the_hardlink_warning() -> None:
    assert devdeclared.hardlink_notice('Resolved 3 packages', {}) is None


def test_workstation_retention_prunes_the_machines_own_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache = tmp_path / '.uv-cache'
    cache.mkdir()
    monkeypatch.setattr(_retention_home.shutil, 'which', lambda _name: 'uv')
    policy = retentionplan.Policy()
    plan = retentionplan.workstation_plan([], policy, now=retentionplan.datetime.now(retentionplan.UTC), uv_cache=cache)
    assert ('uv', 'cache', 'prune', '--cache-dir', str(cache)) in plan.commands


def test_a_declared_cache_does_not_reach_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _uv_env(monkeypatch, {UV_CACHE: str(tmp_path / 'c')}, ['git', 'fetch'])
    assert UV_CACHE_ENV not in env


@pytest.mark.parametrize('declared', ['relative/cache', 'Z:/no/such/parent/at/all/cache'])
def test_a_relative_or_parentless_cache_is_refused_by_key_and_door(declared: str) -> None:
    with pytest.raises(devdeclared.UvCacheRefused, match=r'dep: \[dev\] uv_cache') as raised:
        devdeclared.uv_env({}, door='dep', live={OWN_TABLE: {UV_CACHE: declared}})
    assert 'absolute path on a local disk' in str(raised.value)


def test_the_render_carries_the_host_cache_into_the_machine_file(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('os = "windows"', 'os = "windows"\nuv_cache = "D:/uv-cache"'))
    rendered = tomllib.loads(devhost.render(clone, 'ws', {}))
    assert rendered[OWN_TABLE][UV_CACHE] == 'D:/uv-cache'
    undeclared = tomllib.loads(devhost.render(_clone(tmp_path / 'b'), 'ws', {}))
    assert UV_CACHE not in undeclared[OWN_TABLE]


def test_a_declared_native_build_env_is_read_from_the_render_and_undeclared_is_empty() -> None:
    """``[dev] native_build_env`` renders as ``[devhost] native_build_env``: the env a weak host's native build runs."""
    declared = {'CARGO_PROFILE_RELEASE_LTO': 'thin', 'CARGO_BUILD_JOBS': 1}
    live = {OWN_TABLE: {devdeclared.NATIVE_BUILD_ENV: declared}}
    assert devdeclared.native_build_env(live=live) == {'CARGO_PROFILE_RELEASE_LTO': 'thin', 'CARGO_BUILD_JOBS': '1'}
    assert devdeclared.native_build_env(live={OWN_TABLE: {}}) == {}

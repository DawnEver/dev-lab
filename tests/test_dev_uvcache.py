"""A declared ``[dev] uv_cache`` reaches every uv this machine runs; undeclared, uv keeps its default."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import devdeclared, devhost, netverb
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


def test_undeclared_leaves_the_cache_to_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _uv_env(monkeypatch, {}, ['uv', 'sync', '--frozen'])
    assert UV_CACHE_ENV not in env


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

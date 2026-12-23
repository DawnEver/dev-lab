"""The effective ``[dev]`` declaration of a host: the family's table under the host file's.

Split from :mod:`dev_lab.dev.devhost` at the module-size band (2026-11-20) so the credential doors
(:mod:`dev_lab.dev.forgecredential`, :mod:`dev_lab.dev.devcredential`) read a machine's declaration without the
render. It owns ``OWN_TABLE``, the machine file's record of the host and clone it was rendered from. A host
with no host file falls back to the family's default profile (:mod:`dev_lab.dev.devprofile`).

It also derives, in ONE place, the environment of every uv this machine runs (:func:`uv_env`) and where its cache
lives (:func:`uv_cache`). The cache must share a filesystem with the venvs: uv hardlinks every installed file from
it, and across volumes it falls back to a full copy per venv (2026-12-05: cache on C:, checkouts on D:, every
venv a copy). So a workstation's cache is ``<parent of its [repos] dev-lab checkout>/.uv-cache`` -- beside the
checkouts, on their volume -- unless its host file declares ``[dev] uv_cache`` (an absolute path on a local disk,
rendered as the machine file's ``[devhost] uv_cache``), which wins; a profile on a mounted disk (os error 1224)
needs no declaration any more once its checkouts are local. :mod:`dev_lab.dev.dep` and :mod:`dev_lab.dev.netverb`
run uv with ``UV_CACHE_DIR`` set to it, and workstation retention prunes that same cache. A uv that still printed
``Failed to hardlink files`` is turned into one named notice (:func:`hardlink_notice`). An HPC account's cache is
its own (:func:`dev_lab.dev.hpcaccount.spec.uv_cache`): its environment already carries ``UV_CACHE_DIR``, which the
derived default never overrides.

AN EPHEMERAL BOX KEEPS ONLY ITS PERSISTENT ROOT across a reboot (2026-12-11: a seat box kept only the user
profile; every restart lost the venvs' base pythons, the uv cache and the rust toolchain). Its host file declares
``[dev] persist = "<absolute path that survives>"`` (rendered as ``[devhost] persist``) and every tool home is
derived under it (:data:`PERSISTED_HOMES`): the uv cache, uv's managed pythons, ``RUSTUP_HOME`` and ``CARGO_HOME``
(whose ``bin`` leads ``PATH``). A declared ``uv_cache`` still wins for the cache. What cannot persist is rebuilt at
session start (:mod:`dev_lab.dev.ephemeralbox`).
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, cast

from lab_commons import config as machineconfig

from dev_lab.dev import devprofile
from dev_lab.dev.devprofile import merge

__all__ = [
    'NATIVE_BUILD_ENV',
    'OWN_TABLE',
    'PERSIST',
    'PERSISTED_HOMES',
    'UV_CACHE',
    'UV_CACHE_ENV',
    'UvCacheRefused',
    'declared',
    'declared_by',
    'hardlink_notice',
    'layered',
    'native_build_env',
    'persisted',
    'persisted_env',
    'this_machine',
    'uv_cache',
    'uv_env',
]

#: The render's own table in a machine file: which host and clone it came from.
OWN_TABLE: Final = 'devhost'
#: The host file's ``[dev]`` key naming this machine's uv cache, rendered under :data:`OWN_TABLE`.
UV_CACHE: Final = 'uv_cache'
#: The variable uv reads its cache location from.
UV_CACHE_ENV: Final = 'UV_CACHE_DIR'
#: The host file's ``[dev]`` key naming the root an ephemeral box keeps across a reboot, under :data:`OWN_TABLE`.
PERSIST: Final = 'persist'
#: Each tool home derived under a declared :data:`PERSIST` root: variable -> directory name.
PERSISTED_HOMES: Final = {
    UV_CACHE_ENV: 'uv-cache',
    'UV_PYTHON_INSTALL_DIR': 'uv-python',
    'RUSTUP_HOME': 'rustup',
    'CARGO_HOME': 'cargo',
}
#: The derived cache's name, beside this machine's dev-lab checkout (on the checkouts' volume).
DERIVED_CACHE: Final = '.uv-cache'
#: What uv prints when the cache and the venv sit on different filesystems.
HARDLINK_FAILED: Final = 'Failed to hardlink files'


class UvCacheRefused(ValueError):
    """The declared uv cache (or persistent root) is not an absolute path whose parent exists."""


def persisted(*, door: str, live: Mapping[str, Any] | None = None) -> Path | None:
    """The root this box keeps across a reboot (``[devhost] persist``), or ``None``: the box is not ephemeral."""
    tables = machineconfig.machine() if live is None else live
    table: Mapping[str, Any] = tables.get(OWN_TABLE) or {}
    root: object = table.get(PERSIST)
    if root is None:
        return None
    path = Path(str(root))
    if not path.is_absolute() or not path.parent.is_dir():
        msg = (
            f'{door}: [dev] {PERSIST} = {root!r} (machine file [{OWN_TABLE}] {PERSIST}) is not an absolute path whose '
            'parent exists; declare the absolute path the box keeps across a reboot in the host file and re-render'
        )
        raise UvCacheRefused(msg)
    return path


def persisted_env(base: Mapping[str, str], *, door: str, live: Mapping[str, Any] | None = None) -> dict[str, str]:
    """*base* with every :data:`PERSISTED_HOMES` home under the declared root, ``CARGO_HOME/bin`` first on ``PATH``.

    Not ephemeral: *base* unchanged. The uv cache is left to :func:`uv_cache` (a declared one wins).
    """
    root = persisted(door=door, live=live)
    if root is None:
        return dict(base)
    homes = {var: str(root / name) for var, name in PERSISTED_HOMES.items() if var != UV_CACHE_ENV}
    path_var = next((key for key in base if key.upper() == 'PATH'), 'PATH')
    cargo_bin = str(Path(homes['CARGO_HOME']) / 'bin')
    return {**base, **homes, path_var: os.pathsep.join(filter(None, (cargo_bin, base.get(path_var, ''))))}


def _read(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding='utf-8'))


def layered(live: Mapping[str, Any]) -> dict[str, Any]:
    """*live* over the family file its ``[family] source`` names (``[dev]`` aside): the whole machine a reader sees.

    A rendered machine file holds the host and local layers only; a caller handed the whole file (drift, the
    family-repo census) reads family facts through this view, never from a copy in the machine file.
    """
    declared: object = live.get(machineconfig.FAMILY_TABLE)
    if not isinstance(declared, Mapping) or 'source' not in declared:
        return dict(live)
    declared_family = cast('Mapping[str, Any]', declared)
    source = Path(str(declared_family['source'])).expanduser()
    path = source / str(declared_family.get('file', 'family.toml')) if source.is_dir() else source
    family = {k: v for k, v in _read(path).items() if k != 'dev'} if path.is_file() else {}
    return merge(family, live)


def declared(host_file: Path, family_file: Path) -> dict[str, Any]:
    """The effective ``[dev]``: the family's under the host's -- under the default profile's for an undeclared host."""
    family = _read(family_file) if family_file.is_file() else {}
    shared = devprofile.family_dev(family)
    if not host_file.is_file():
        host, _ = devprofile.host_declaration(family_file.parent, host_file.stem)
        return {**shared, **host['dev']}  # the profile REPLACES a shared key: its forges = {} grants no account
    return merge(shared, devprofile.with_profile(_read(host_file), family).get('dev', {}))


def declared_by(own: Mapping[str, Any]) -> dict[str, Any]:
    """The effective ``[dev]`` of the host and clone a render recorded (*own*: its ``host`` and ``source``)."""
    if not own.get('host') or not own.get('source'):
        return {}
    source = Path(own['source'])
    return declared(source / 'hosts' / f'{own["host"]}.toml', source / 'family.toml')


def this_machine(host_config: Path | None = None) -> dict[str, Any]:
    """The effective ``[dev]`` of *host_config*, else of the host and clone this machine's render records."""
    if host_config is not None:
        return declared(host_config, host_config.parent.parent / 'family.toml')
    return declared_by(machineconfig.machine().get(OWN_TABLE, {}))


def uv_cache(*, door: str, live: Mapping[str, Any] | None = None) -> tuple[Path, bool] | None:
    """The machine's uv cache and whether it was declared: ``[devhost] uv_cache``, else beside ``[repos] dev-lab``.

    ``None`` when neither is known (no declaration and no dev-lab checkout recorded). *live* is a machine file's
    tables (default: this machine's); *door* names the caller in a refusal.
    """
    tables = machineconfig.machine() if live is None else live
    table: Mapping[str, Any] = tables.get(OWN_TABLE) or {}
    declared_cache: object = table.get(UV_CACHE)
    if declared_cache is None and (root := persisted(door=door, live=tables)) is not None:
        return root / PERSISTED_HOMES[UV_CACHE_ENV], True
    if declared_cache is None:
        repos: Mapping[str, Any] = tables.get('repos') or {}
        checkout: object = repos.get('dev-lab')
        return None if not checkout else (Path(str(checkout)).expanduser().parent / DERIVED_CACHE, False)
    path = Path(str(declared_cache))
    if not path.is_absolute() or not path.parent.is_dir():
        msg = (
            f'{door}: [dev] {UV_CACHE} = {declared_cache!r} (machine file [{OWN_TABLE}] {UV_CACHE}) is not an absolute '
            'path whose parent exists; declare an absolute path on a local disk in the host file and re-render the '
            'machine file'
        )
        raise UvCacheRefused(msg)
    return path, True


def uv_env(base: Mapping[str, str], *, door: str, live: Mapping[str, Any] | None = None) -> dict[str, str]:
    """*base* with ``UV_CACHE_DIR`` set to :func:`uv_cache`, on an ephemeral box every persisted home too.

    A declared cache always wins; the derived one only fills an unset ``UV_CACHE_DIR`` (an HPC account's
    environment exports its own). Neither known: *base* unchanged (uv's default).
    """
    base = persisted_env(base, door=door, live=live)
    found = uv_cache(door=door, live=live)
    if found is None or (not found[1] and base.get(UV_CACHE_ENV)):
        return dict(base)
    return {**base, UV_CACHE_ENV: str(found[0])}


def hardlink_notice(output: str, env: Mapping[str, str]) -> str | None:
    """The named notice for a uv that fell back to copying (*output* names :data:`HARDLINK_FAILED`); else ``None``."""
    if HARDLINK_FAILED not in output:
        return None
    cache = env.get(UV_CACHE_ENV) or "uv's default cache"
    return (
        f'UV-CACHE-OFF-VOLUME: uv printed "{HARDLINK_FAILED}": its cache ({cache}) and the venvs are on different '
        'filesystems, so every venv is a full copy. Door: declare [dev] uv_cache = "<absolute path on the venvs '
        'volume>" in this host file and re-render the machine file (docs-src/dev/topology.md, a workstation).'
    )


#: The ``[dev]`` key naming the environment this machine's native builds run under (a light host's low-memory
#: profile, e.g. thin LTO and one job), in its host file or its profile (D243), rendered under :data:`OWN_TABLE`.
NATIVE_BUILD_ENV: Final = 'native_build_env'


def native_build_env(*, live: Mapping[str, Any] | None = None) -> dict[str, str]:
    """The env overrides this machine's native builds run under (``[devhost] native_build_env``); ``{}`` undeclared.

    *live* is a machine file's tables (default: this machine's). Its one reader is
    :func:`dev_lab.dev.heavybox.fit_build`, which runs the build under them and prices it by their profile.
    """
    tables = machineconfig.machine() if live is None else live
    table: Mapping[str, Any] = tables.get(OWN_TABLE) or {}
    declared_env: Mapping[str, Any] = table.get(NATIVE_BUILD_ENV) or {}
    return {str(key): str(value) for key, value in declared_env.items()}

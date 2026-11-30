"""The effective ``[dev]`` declaration of a host: the family's table under the host file's.

Split from :mod:`dev_lab.dev.devhost` at the module-size band (2026-11-20) so the credential doors
(:mod:`dev_lab.dev.forgecredential`, :mod:`dev_lab.dev.devcredential`) read a machine's declaration without the
render. It owns ``OWN_TABLE``, the machine file's record of the host and clone it was rendered from. A host
with no host file falls back to the family's default profile (:mod:`dev_lab.dev.devprofile`).

It also derives, in ONE place, the environment of every uv this machine runs (:func:`uv_env`). A workstation whose
user profile is a mounted profile disk cannot hold uv's default cache: a venv rebuild there fails with os error 1224
(a file with a user-mapped section open). Its host file declares ``[dev] uv_cache`` (an absolute path on a local
disk), rendered as the machine file's ``[devhost] uv_cache``; :mod:`dev_lab.dev.dep` and :mod:`dev_lab.dev.netverb`
run uv with ``UV_CACHE_DIR`` set to it. Undeclared, the environment is handed on untouched (uv's default). An HPC
account's cache is its own (:func:`dev_lab.dev.hpcaccount.spec.uv_cache`).
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from lab_commons import config as machineconfig

from dev_lab.dev import devprofile

__all__ = [
    'OWN_TABLE',
    'UV_CACHE',
    'UV_CACHE_ENV',
    'UvCacheRefused',
    'declared',
    'declared_by',
    'host_needs',
    'layered',
    'merge',
    'this_machine',
    'uv_env',
]

#: The render's own table in a machine file: which host and clone it came from.
OWN_TABLE: Final = 'devhost'
#: The host file's ``[dev]`` key naming this machine's uv cache, rendered under :data:`OWN_TABLE`.
UV_CACHE: Final = 'uv_cache'
#: The variable uv reads its cache location from.
UV_CACHE_ENV: Final = 'UV_CACHE_DIR'


#: The host file's ``[dev]`` key declaring a CUDA GPU (a bool), rendered under :data:`OWN_TABLE`. Declared, never
#: probed (v1 #13 65176): the host's declaration picks which build of an accelerated package a sync installs.
CUDA: Final = 'cuda'
#: The need a host declaring a CUDA GPU carries, and the one every other host carries: a repo maps each to an extra
#: in ``[tool.dev_lab.dep] needs`` (e.g. ``host-cuda = "torch-cuda"``); a repo mapping neither installs as before.
HOST_NEEDS: Final = {True: 'host-cuda', False: 'host-cpu'}


def host_needs(live: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """The needs this machine's declaration carries into every ``dep`` sync: :data:`HOST_NEEDS` of its ``cuda``."""
    table: Mapping[str, Any] = (machineconfig.machine() if live is None else live).get(OWN_TABLE) or {}
    return (HOST_NEEDS[table.get(CUDA) is True],)


class UvCacheRefused(ValueError):
    """The declared uv cache is not an absolute path whose parent exists."""


def _read(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding='utf-8'))


def merge(under: Mapping[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    """*under* with *over* laid on top, tables merged key by key and every other value replaced."""
    out = dict(under)
    for key, value in over.items():
        both = isinstance(value, Mapping) and isinstance(out.get(key), Mapping)
        out[key] = merge(out[key], value) if both else value
    return out


def layered(live: Mapping[str, Any]) -> dict[str, Any]:
    """*live* over the family file its ``[family] source`` names (``[dev]`` aside): the whole machine a reader sees.

    A rendered machine file holds the host and local layers only; a caller handed the whole file (drift, the
    family-repo census) reads family facts through this view, never from a copy in the machine file.
    """
    declared_family = live.get(machineconfig.FAMILY_TABLE)
    if not isinstance(declared_family, Mapping) or 'source' not in declared_family:
        return dict(live)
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
    return merge(shared, _read(host_file).get('dev', {}))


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


def uv_env(base: Mapping[str, str], *, door: str, live: Mapping[str, Any] | None = None) -> dict[str, str]:
    """*base* with ``UV_CACHE_DIR`` set to the declared uv cache; *base* unchanged when none is declared.

    *live* is a machine file's tables (default: this machine's); *door* names the caller in a refusal.
    """
    table: Mapping[str, Any] = (machineconfig.machine() if live is None else live).get(OWN_TABLE) or {}
    declared_cache: object = table.get(UV_CACHE)
    if declared_cache is None:
        return dict(base)
    path = Path(str(declared_cache))
    if not path.is_absolute() or not path.parent.is_dir():
        msg = (
            f'{door}: [dev] {UV_CACHE} = {declared_cache!r} (machine file [{OWN_TABLE}] {UV_CACHE}) is not an absolute '
            'path whose parent exists; declare an absolute path on a local disk in the host file and re-render the '
            'machine file'
        )
        raise UvCacheRefused(msg)
    return {**base, UV_CACHE_ENV: str(path)}

"""The profiles a host renders: the safe default of an undeclared machine, and the shared profile a host names.

A HOST CLASS is written once (user ruling 2026-12-06): the family file's ``[profiles.<name>]`` holds the tables every
host of the class would otherwise repeat -- ``[dev.vendors.*]``, ``[capabilities.*]``, ``[writeroots]`` and ``[dev]
native_build_env`` (D243; :data:`PROFILE_TABLES`) -- and a host file names its class in one top-level line,
``profile = "<name>"``, or an ordered list of them, ``profile = ["workstation", "light"]`` (D249: a later profile
overlays an earlier, the host file overlays all; two of them setting one leaf is refused unless the leaf is
:data:`~dev_lab.dev.devschema.OVERRIDABLE`). Its parsed declaration (:func:`host_declaration`,
:func:`with_profile`) is the profiles with the host file laid over them, so the render and the effective ``[dev]``
read one merge. A host file restating a profile leaf, or naming no profile the family holds, is refused
(:func:`profile_defects`): one fact, one place.

A machine the config source does not declare yet renders ONE safe default; its refused doors say how to enroll.

The family file declares the default ONCE, as ``[dev.default]`` (user ruling 2026-11-16, issue 638): no forge
write account (``forges = {}``), no HPC roles (``hpc = []``), no vendor seats, hooks warn-only (``hooks =
"warn"``). ``devhost render`` reads it for a host with no ``hosts/<name>.toml`` and stamps the machine file's
``[devhost] unmanaged = "<name>"``; every door refusing a write or HPC action there names :func:`enrollment`.

``[dev] bridge.hpc`` (user ruling 2026-11-16: on EVERY development machine, so the family declares it) renders as
the machine file's ``[bridge.hpc]``: the HPC usage read door the session bridge runs for the agents dashboard
(``command``, an argv) and its cadence (``cadence``, a duration such as ``"6 h"``). The command's interpreter is
DERIVED, never declared or invented (#782, D96): the ``.venv`` pointer of the machine's dev-lab checkout
(``[repos] dev-lab``, the local fact ``devhost local set repos.dev-lab`` sets), spelled by the declared
``[dev] os``, else this platform (:func:`bridge_python`). That pointer is the checkout's single current
environment, outside every worktree and kept on the lock by the venv follow, so the path never moves and two renders
from different envs agree byte for byte.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.dev.devschema import CADENCE_DEFAULT, OVERRIDABLE, channel_defects
from dev_lab.dev.venvpath import current_os_name, running_interpreter, venv_interpreter

__all__ = [
    'BRIDGE_CHECKOUT', 'DEFAULT_TABLE', 'HPC_READ_DOOR', 'PROFILES', 'PROFILE_KEY', 'PROFILE_TABLES', 'UNMANAGED',
    'bridge_python', 'bridge_tables', 'enrollment', 'family_dev', 'family_profile_defects', 'host_declaration',
    'merge', 'profile_defects', 'profile_names', 'refusal', 'unmanaged', 'with_profile',
]  # fmt: skip

#: The family table holding one shared profile per host class: ``[profiles.<name>]``.
PROFILES: Final = 'profiles'
#: The host file's top-level key naming its profile.
PROFILE_KEY: Final = 'profile'
#: The dotted tables a profile may hold: what every host of a class repeats, never a machine's own fact.
#: ``dev.native_build_env`` (D243: native_build_env goes in a profile): a light class's build profile, written once.
PROFILE_TABLES: Final = ('dev.vendors', 'dev.channels', 'dev.native_build_env', 'capabilities', 'writeroots')
#: The family ``[dev]`` sub-table that IS the default profile.
DEFAULT_TABLE: Final = 'default'
#: The ``[devhost]`` key stamping a render of the default: the hostname it was rendered for.
UNMANAGED: Final = 'unmanaged'
#: The HPC usage read door's module arguments (``dev_lab.dev.hpcusage``), run by the session bridge's collector.
HPC_READ_DOOR: Final = ('-m', 'dev_lab.dev.hpcusage', 'report', '--json')
#: The ``[repos]`` checkout whose ``.venv`` pointer runs the bridge's command (:func:`bridge_python`).
BRIDGE_CHECKOUT: Final = 'dev-lab'


def _read(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding='utf-8'))


def family_dev(family: Mapping[str, Any]) -> dict[str, Any]:
    """The family ``[dev]`` every machine shares: the default profile aside."""
    return {k: v for k, v in family.get('dev', {}).items() if k != DEFAULT_TABLE}


def _leaves(table: Mapping[str, Any], prefix: str = '') -> list[str]:
    found: list[str] = []
    for key, value in table.items():
        inner = cast('Mapping[str, Any]', value) if isinstance(value, Mapping) else None
        found += _leaves(inner, f'{prefix}{key}.') if inner else [f'{prefix}{key}']
    return found


def merge(under: Mapping[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    """*under* with *over* laid on top, tables merged key by key and every other value replaced."""
    out = dict(under)
    for key, value in over.items():
        below: object = out.get(key)
        out[key] = (
            merge(cast('Mapping[str, Any]', below), cast('Mapping[str, Any]', value))
            if isinstance(value, Mapping) and isinstance(below, Mapping)
            else value
        )
    return out


def profile_names(host: Mapping[str, Any]) -> list[object]:
    """The profiles *host*'s ``profile`` line names, in order: one string is the one-element list (D249)."""
    named: object = host.get(PROFILE_KEY, [])
    if isinstance(named, list):
        return list(cast('list[object]', named))
    return [named]


def _overridable(leaf: str) -> bool:
    return any(leaf == f'dev.{key}' or leaf.startswith(f'dev.{key}.') for key in OVERRIDABLE)


def profile_defects(host: Mapping[str, Any], family: Mapping[str, Any]) -> list[str]:
    """Why *host*'s ``profile`` line does not merge.

    A name with no family profile; two of its profiles setting the same leaf (unless it is :data:`OVERRIDABLE`,
    D249); or the host restating a leaf any of them sets.
    """
    if PROFILE_KEY not in host:
        return []
    profiles, names = family.get(PROFILES, {}), profile_names(host)
    declared = ', '.join(sorted(profiles)) or 'none'
    found = [
        f'{PROFILE_KEY} names "{name}", no family.toml [{PROFILES}.{name}] (declared: {declared}): name one of them, '
        'or declare the profile in family.toml through its pull request'
        for name in names or ['']
        if not isinstance(name, str) or not isinstance(profiles.get(name), Mapping)
    ]
    if found:
        return found
    owner: dict[str, str] = {}
    for name in cast('list[str]', names):
        for leaf in _leaves(profiles[name]):
            if leaf in owner and not _overridable(leaf):
                found.append(
                    f'{leaf} is set by both profile "{owner[leaf]}" and profile "{name}": the profiles of a host share '
                    f'no leaf -- keep it in one of [{PROFILES}.{owner[leaf]}], [{PROFILES}.{name}]'
                )
            owner.setdefault(leaf, name)
    return found + [
        f'{leaf} restates profile "{owner[leaf]}": the value lives once, in family.toml [{PROFILES}.{owner[leaf]}]; '
        'drop it here'
        for leaf in _leaves({k: v for k, v in host.items() if k != PROFILE_KEY})
        if leaf in owner
    ]


def with_profile(host: Mapping[str, Any], family: Mapping[str, Any]) -> dict[str, Any]:
    """*host* laid over the family profiles its ``profile`` line names, in order (a later one over an earlier).

    Raises:
        ValueError: :func:`profile_defects` -- each line names the leaf and where it lives.

    """
    if found := profile_defects(host, family):
        raise ValueError('; '.join(found))
    layered: dict[str, Any] = {}
    for name in cast('list[str]', profile_names(host)) if PROFILE_KEY in host else []:
        layered = merge(layered, family[PROFILES][name])
    return merge(layered, {k: v for k, v in host.items() if k != PROFILE_KEY})


def family_profile_defects(family: Mapping[str, Any]) -> list[str]:
    """Each family profile leaf outside :data:`PROFILE_TABLES`, and each malformed ``dev.channels`` of a profile.

    A profile shares a host class's tables, nothing else.
    """
    found: list[str] = []
    for name, profile in family.get(PROFILES, {}).items():
        if not isinstance(profile, Mapping):
            found.append(f'[{PROFILES}.{name}] must be a table')
            continue
        tables = cast('Mapping[str, Any]', profile)
        found += [
            f'[{PROFILES}.{name}] {leaf} is not a profile table -- a profile holds {", ".join(PROFILE_TABLES)}; a '
            "machine's own fact lives in its host file"
            for leaf in _leaves(tables)
            if not any(leaf == table or leaf.startswith(f'{table}.') for table in PROFILE_TABLES)
        ]
        dev = tables.get('dev')
        if isinstance(dev, Mapping) and 'channels' in dev:
            found += channel_defects(cast('Mapping[str, Any]', dev)['channels'], f'[{PROFILES}.{name}] dev.channels')
    return found


def host_declaration(clone: Path, host: str) -> tuple[dict[str, Any], bool]:
    """*host*'s parsed host file over its profile (:func:`with_profile`), else the default profile (``True``).

    Raises:
        LookupError: neither the host file nor the family's ``[dev.default]`` exists.
        TypeError: the family's ``default`` is not a table.
        ValueError: the host file's profile line does not merge (:func:`profile_defects`).

    """
    path = clone / 'hosts' / f'{host}.toml'
    family = _read(clone / 'family.toml') if (clone / 'family.toml').is_file() else {}
    if path.is_file():
        return with_profile(_read(path), family), False
    default = family.get('dev', {}).get(DEFAULT_TABLE)
    if default is None:
        msg = f'{host!r} has no hosts/{host}.toml and {clone / "family.toml"} declares no [dev.{DEFAULT_TABLE}]'
        raise LookupError(msg)
    if not isinstance(default, Mapping):
        msg = f'{clone / "family.toml"} [dev] {DEFAULT_TABLE} must be a table'
        raise TypeError(msg)
    return {'dev': dict(default)}, True


#: How a change to the config source is proposed: IN ITS OWN CHECKOUT (a family repo), never from this repo -- a
#: worktree there pushes under the config source's own hooks and opens its PR on its own forge (#745).
PROPOSE: Final = (
    "propose it in the config source's own checkout (its [repos] path in the machine file): "
    'git -C <that path> worktree add .claude/worktrees/<feature> -b pr/<task>/<feature> origin/<its branch>, '
    'edit there, then push and `python -m dev_lab.dev.forge pr create` FROM that worktree, '
    'so its own hooks judge the push and its own forge takes the PR'
)


def enrollment(host: str) -> str:
    """The one enrollment door for unmanaged *host*."""
    return (
        f'this machine is UNMANAGED ({host!r} renders the family default): enroll it -- declare hosts/{host}.toml in '
        f'the config source from family.toml [dev.{DEFAULT_TABLE}] through a pull request ({PROPOSE}), then '
        f'{running_interpreter()} -m dev_lab.dev.devhost render --host {host} --write'
    )


def unmanaged(live: Mapping[str, Any]) -> str | None:
    """The hostname a *live* machine file was rendered for from the default, else ``None``."""
    return live.get('devhost', {}).get(UNMANAGED) or None


def refusal(live: Mapping[str, Any], action: str) -> str | None:
    """Why *action* (a write or HPC door) is refused on this machine, naming the enrollment door; None if managed."""
    host = unmanaged(live)
    return f'{action} refused: {enrollment(host)}' if host else None


def bridge_python(live: Mapping[str, Any], os: str) -> str:
    """The interpreter the bridge runs: ``<[repos] dev-lab>/.venv/<layout of *os*>``, the pointer, never resolved.

    *os* is the host's declared ``[dev] os``; ``windows`` (any case) spells the ``nt`` layout, every other declared
    value the ``posix`` one. An UNDECLARED os (the family default an unmanaged machine renders, or a host file
    without it) is the platform of the machine rendering its own file (:func:`current_os_name`) -- never a guessed
    ``posix``, which wrote ``.venv/bin/python`` into a Windows machine's ``[bridge.hpc]`` (2026-11-22).

    Raises:
        ValueError: the *live* machine file names no ``[repos] dev-lab`` checkout -- the one local fact it derives from.

    """
    repos = live.get('repos')
    checkout = repos.get(BRIDGE_CHECKOUT) if isinstance(repos, Mapping) else None
    if not checkout:
        msg = (f'[dev] bridge.hpc is declared and its interpreter is derived from the dev-lab checkout, but this '
               f'machine names no [repos] {BRIDGE_CHECKOUT}: {running_interpreter()} -m dev_lab.dev.devhost local set '
               f'repos.{BRIDGE_CHECKOUT} <absolute path of the dev-lab main checkout>')  # fmt: skip
        raise ValueError(msg)
    os_name = ('nt' if os.lower() == 'windows' else 'posix') if os else current_os_name()
    return Path(checkout, venv_interpreter(os_name=os_name)).as_posix()


def bridge_tables(dev: Mapping[str, Any], live: Mapping[str, Any]) -> dict[str, Any]:
    """The machine file's ``[bridge]`` rendered from an effective ``[dev] bridge``; ``{}`` when undeclared.

    Raises:
        ValueError: a bridge is declared but the *live* machine file names no ``[repos] dev-lab`` to derive its
            interpreter from -- never the caller's interpreter, which is one worktree's env (#782).

    """
    hpc = dev.get('bridge', {}).get('hpc')
    if not isinstance(hpc, Mapping):
        return {}
    command = [bridge_python(live, str(dev.get('os', ''))), *HPC_READ_DOOR]
    return {'bridge': {'hpc': {'command': command, 'cadence': hpc.get('cadence', CADENCE_DEFAULT)}}}

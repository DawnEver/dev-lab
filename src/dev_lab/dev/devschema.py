"""The ``[dev]`` table of a development machine's host file: its keys, its checks, and what they derive.

:mod:`dev_lab.dev.devhost` renders and compares with it; :mod:`dev_lab.ops.configcheck` checks with it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any, Final

from lab_commons import config as machineconfig
from lab_commons.quantity import QuantityRefused, Renamed, parse, refuse_renamed

from dev_lab.dev import allocation, devservers, remote
from dev_lab.dev.retired import family
from dev_lab.ops import clientkeys

__all__ = [
    'BRIDGE',
    'BRIDGE_HPC',
    'CADENCE_BOUNDS',
    'CHANNELS_TABLE',
    'CPU_SHARES',
    'FAMILY_ONLY',
    'FORGE_REACH',
    'HELPERS',
    'HOOK_MODES',
    'HOST_ONLY',
    'HPC_REACH',
    'LOWER_ONLY',
    'MACHINE_TABLES',
    'RENAMED',
    'RESOURCES',
    'SCHEMA',
    'SSH',
    'SSH_HOLD',
    'VENDOR',
    'VENDOR_FEATURE',
    'app_tables',
    'capability_seat_refusals',
    'channel_defects',
    'check',
    'check_family',
    'declared_channels',
    'hpc_reach',
    'ssh_defects',
    'usable',
]  # fmt: skip

#: One vendor install's keys. ``seats`` (a positive int or "unlimited") is parsed by lab-commons ``seat_count`` in
#: :func:`dev_lab.ops.configcheck.vendor_seat_defects`, not here: this module is on the hook path, the box is not.
#: ``in_use`` -- the live processes that mean a seat is taken (``{ process = [...] }``); every TABLE-valued key is a
#: SUB-FEATURE of the vendor's licence (``[dev.vendors.ansys.mapdl]``), its keys :data:`VENDOR_FEATURE` (D243: every
#: software seat lives under ``[dev.vendors.<v>]``).
VENDOR: Final = {
    'seats': object, 'version': str, 'home': str, 'license_server': str, 'license_feature': str, 'in_use': dict,
}  # fmt: skip
#: A vendor sub-feature's keys: its own seats, what marks one taken, and its licence feature name.
VENDOR_FEATURE: Final = {'seats': object, 'in_use': dict, 'license_feature': str}
#: Every ``[dev]`` key and its type; ``vendors`` and ``forges`` are tables of named entries.
SCHEMA: Final = {
    'hpc': list, 'ref': str, 'os': str, 'forges': dict, 'vendors': dict, 'resources': dict, 'detect': dict,
    'helpers': dict, 'channels': dict, 'bridge': dict, 'hooks': str, 'default': dict, 'apps': list,
    'client_keys': list, 'hostname': str, 'forge_reach': list, 'servers': dict,
    'operates_servers': bool, 'hpc_reach': dict, 'uv_cache': str, 'uv_python': str, 'native_build_env': dict,
    'session_worktrees': int, 'persist': str,
}  # fmt: skip
#: ``[dev] session_worktrees``: the most live linked worktrees one agent session holds per checkout -- the family
#: default in ``family.toml``, a host may declare its own; enforced when a lane is cut
#: (:mod:`dev_lab.dev.sessionworktrees`). Undeclared: no cap.
SESSION_WORKTREES: Final = 'session_worktrees'
#: ``[dev] forge_reach``: the transports this machine reaches the forge's approval doors (consent, break-glass) by,
#: in its order of preference -- ``ssh`` (port 22) and/or ``https`` (443, :mod:`dev_lab.ops.httpsdoor`). Undeclared
#: is ``["ssh"]``. Rendered as the machine file's ``[devhost] forge_reach``; read by
#: :func:`dev_lab.ops.consent.door.endpoint_send`.
FORGE_REACH: Final = ('ssh', 'https')
#: ``[dev] hpc_reach = { <cluster> = "direct" | "vpn" }``: how this machine's network reaches each family
#: ``[hpc.clusters]`` cluster's login hosts -- ``direct`` (its site network takes ssh from here) or ``vpn`` (only once
#: the site VPN is connected). Rendered as the machine file's ``[hpc.cluster_reach.<cluster>]`` with the direct hosts
#: (:func:`dev_lab.dev.devhost.render`); checked before every ssh to a login host by
#: :func:`lab_commons.hpc.reach.require` (whose ``REACH`` this mirrors -- it cannot import dev-lab).
HPC_REACH: Final = ('direct', 'vpn')
#: ``[dev] bridge``: what the session bridge runs on this machine -- ``hpc`` (:data:`BRIDGE_HPC`), the HPC usage
#: collector for the agents dashboard, rendered as the machine file's ``[bridge.hpc]``.
BRIDGE: Final = {'hpc': dict}
#: ``[dev] bridge.hpc``: ``cadence`` -- the read cadence, a duration (``"6 h"``; 1 h..168 h; default 6 h).
BRIDGE_HPC: Final = {'cadence': 'duration'}
#: ``cadence`` bounds in seconds: an hourly read at most, a weekly one at least.
CADENCE_BOUNDS: Final = (3600.0, 168 * 3600.0)
#: The cadence an undeclared ``bridge.hpc`` reads at.
CADENCE_DEFAULT: Final = '6 h'
#: ``[dev] hooks``: ``enforce`` -- a firing hook row refuses; ``warn`` -- it only warns (an unmanaged machine).
HOOK_MODES: Final = ('enforce', 'warn')
#: ``[dev]`` keys only the family declares: ``default`` -- the profile an undeclared machine renders
#: (:mod:`dev_lab.dev.devprofile`); ``servers`` -- the servers every workstation operates, by address
#: (:mod:`dev_lab.dev.devservers`).
FAMILY_ONLY: Final = ('default', 'apps', 'servers')
#: ``[dev]`` keys that are one machine's facts and never the family's: ``client_keys`` -- the machine's ssh client
#: public keys, from which a server derives who may reach its approval
#: accounts (:mod:`dev_lab.ops.clientkeys`); ``hostname`` -- the machine's own host name, one of the labels
#: it is known by (:func:`dev_lab.dev.machineroutes.identities`); ``forge_reach`` -- the transports its own network lets
#: it reach the forge by (:data:`FORGE_REACH`); ``hpc_reach`` -- how its network reaches each cluster
#: (:data:`HPC_REACH`); ``uv_cache`` -- the absolute path uv caches in on this machine, rendered as the machine file's
#: ``[devhost] uv_cache`` (:func:`dev_lab.dev.devdeclared.uv_cache`; undeclared is ``.uv-cache`` beside the dev-lab
#: checkout); ``uv_python`` -- the ``UV_PYTHON`` this seat's user environment sets ON PURPOSE, rendered as
#: ``[devhost] uv_python``, which silences the session-start notice of a pin the repo refuses
#: (:mod:`dev_lab.dev.uvpin`); ``native_build_env`` -- the env overrides this machine's native builds run under (a
#: light host's low-memory profile), rendered as ``[devhost] native_build_env``
#: (:func:`dev_lab.dev.devdeclared.native_build_env`); ``persist`` -- the absolute root an EPHEMERAL box keeps across
#: a reboot, rendered as ``[devhost] persist``: every tool home derives under it and session start rebuilds the rest
#: (:func:`dev_lab.dev.devdeclared.persisted`, :mod:`dev_lab.dev.ephemeralbox`).
HOST_ONLY: Final = (
    'client_keys',
    'hostname',
    'forge_reach',
    'operates_servers',
    'hpc_reach',
    'uv_cache',
    'uv_python',
    'native_build_env',
    'persist',
)
#: ``[dev]`` keys the family declares for every machine and a host may OVERRIDE with a different value: ``forges`` --
#: the workstation login is one person's, so another person's machine names its own; ``channels`` -- session channel
#: source -> the user whose messages through it ARE the machine's user (an undeclared channel or user carries no
#: authority): the user's own Telegram is declared ONCE for every dev machine (user ruling 2026-12-14), and another
#: person's machine names its own user; ``session_worktrees`` -- the family cap, a host may declare fewer (user design
#: 2026-12-07; :data:`LOWER_ONLY`). A host restating the family's value is still refused: one fact, one place.
OVERRIDABLE: Final = ('forges', 'channels', 'session_worktrees')
#: The :data:`OVERRIDABLE` keys that are a family CAP: a host may only lower one; a higher value is refused naming it.
LOWER_ONLY: Final = ('session_worktrees',)
#: The machine-file table ``[dev] channels`` renders into, as ``[agent] channels``: its consumer is the agent session
#: (the harness and its channel plugins), not the dev tooling, so the table is named for who reads it.
CHANNELS_TABLE: Final = 'agent'
#: The git credential helpers a ``[dev] helpers.<forge host>`` may declare: ``store`` -- that host reads ONLY
#: ``~/.git-credentials`` (a narrowly scoped bot token), every other host keeps the machine's own helper.
HELPERS: Final = ('store',)
#: The box's hardware; a SHARED box also declares the part this user holds (``allotted_*``), read before the total.
#: ``class`` demotes a strong host to light, its one value ``"light"`` (D247; judged by
#: :func:`dev_lab.dev.hostclass.class_defects`).
#: ``memory`` and ``allotted_memory`` are sizes in GiB (``memory = "32 GiB"``, :mod:`lab_commons.quantity`).
RESOURCES: Final = {
    'cpu': str, 'cores': int, 'logical_cores': int, 'memory': 'size', 'gpu': str, 'shared': bool,
    'allotted_cores': int, 'allotted_memory': 'size', 'cpu_share': str, 'class': str,
}  # fmt: skip
#: How a shared box splits its CPU: ``session-fair`` -- evenly among the ACTIVE login sessions (all of it when alone).
CPU_SHARES: Final = ('session-fair',)
#: Keys the family and host ``[dev]`` must hold between them.
REQUIRED: Final = ('ref',)
#: The machine-file tables a host file may declare for its machine (each open: its consumer owns its keys;
#: ``test_budget`` -- this host's test budget, checked by :func:`dev_lab.dev.testcost.budget_defects`).
MACHINE_TABLES: Final = ('capabilities', 'serve', 'reserve', 'storage', 'test_budget')
#: The machine file's ``[ssh]`` table as a host file declares it (rendered by :func:`dev_lab.dev.devhost.render`,
#: read by :mod:`dev_lab.dev.sshhold`): ``jump`` -- destination -> bastion, the declared per-host route; ``hold`` --
#: :data:`SSH_HOLD`; ``host_keys`` -- endpoint host -> its ``"<type> <base64>"`` host key, the one key a declared
#: endpoint (``[consent]``, ``[breakglass]``) is checked against (:data:`dev_lab.dev.remote.HOST_KEY_RULE`).
SSH: Final = {'jump': dict, 'hold': dict, 'host_keys': dict}
#: ``[ssh.hold]``: the session ceiling and the idle limit, each a duration (``ceiling = "24 h"``, ``idle = "30 min"``).
SSH_HOLD: Final = {'ceiling': 'duration', 'idle': 'duration'}
#: The unit-suffixed keys the 2026-11-25 ruling retired (a value carries its unit), per table, each refused with the
#: line that replaces it (:func:`lab_commons.quantity.refuse_renamed`); never read.
RENAMED: Final = {
    'resources': {'memory_gb': Renamed('memory', 'GiB'), 'allotted_memory_gb': Renamed('allotted_memory', 'GiB')},
    'bridge.hpc': {'cadence_hours': Renamed('cadence', 'h')},
    'ssh.hold': {'max_hours': Renamed('ceiling', 'h'), 'idle_minutes': Renamed('idle', 'min')},
}


def _typed(
    table: Mapping[str, Any], schema: Mapping[str, Any], where: str, renamed: Mapping[str, Renamed] | None = None
) -> list[str]:
    """Defects of *table* against *schema*: a type, or a dimension name read as a quantity (``'size'``)."""
    found = []
    for key, value in table.items():
        if renamed and key in renamed:
            try:
                refuse_renamed(where, {key: value}, renamed)
            except QuantityRefused as retired:
                found.append(str(retired))
        elif key not in schema:
            if not allocation.is_allocation_key(key):  # allocation.key_refusals names its door
                found.append(f'{where}.{key} is not a declared key')
        elif isinstance(schema[key], str):
            try:
                parse(f'{where}.{key}', value, schema[key], positive=True)
            except QuantityRefused as bad:
                found.append(str(bad))
        elif not isinstance(value, schema[key]) or (isinstance(value, bool) and schema[key] is not bool):
            found.append(
                f'{where}.{key} must be {schema[key].__name__ if isinstance(schema[key], type) else "a number"}'
            )
    return found


def _named_lists(table: Mapping[str, Any], key: str, where: str, what: str) -> list[str]:
    entries = table.get(key) if isinstance(table.get(key), dict) else {}
    return [
        f'{where}.{key}.{name} must be a non-empty list of {what}'
        for name, items in entries.items()
        if not (isinstance(items, list) and items and all(isinstance(item, str) for item in items))
    ]


def _resources(table: Mapping[str, Any], where: str) -> list[str]:
    if 'resources' not in table:
        return []
    resources = table['resources']
    if not isinstance(resources, dict):
        return [f'{where}.resources must be a table']
    found = _typed(resources, RESOURCES, f'{where}.resources', RENAMED['resources'])
    if 'cpu_share' in resources and resources['cpu_share'] not in CPU_SHARES:
        found.append(f'{where}.resources.cpu_share {resources["cpu_share"]!r} is not one of {list(CPU_SHARES)}')
    return found


def channel_defects(channels: object, where: str) -> list[str]:
    """Defects of a channel declaration: it must map non-empty source strings to non-empty user strings."""
    if not isinstance(channels, Mapping):
        return [f'{where} must be a table of channel source -> user name']
    return [
        f'{where}.{source!r} = {user!r}: source and user must be non-empty strings'
        for source, user in channels.items()
        if not (isinstance(source, str) and source and isinstance(user, str) and user)
    ]


def ssh_defects(ssh: object, where: str = 'ssh') -> list[str]:
    """Defects of an ``[ssh]`` table: only :data:`SSH` keys; ``jump`` maps destinations to bastions, both non-empty."""
    if not isinstance(ssh, Mapping):
        return [f'{where} must be a table']
    found = _typed(ssh, SSH, where)
    jump = ssh.get('jump')
    if isinstance(jump, dict):
        found += [
            f'{where}.jump.{dest!r} = {bastion!r}: destination and bastion must be non-empty strings'
            for dest, bastion in jump.items()
            if not (isinstance(dest, str) and dest and isinstance(bastion, str) and bastion)
        ]
    hold = ssh.get('hold')
    if isinstance(hold, dict):
        found += _typed(hold, SSH_HOLD, f'{where}.hold', RENAMED['ssh.hold'])
    keys = ssh.get('host_keys')
    if isinstance(keys, dict):
        found += [f'{where}.host_keys.{host!r}: {why}' for host in keys if (why := _host_key_defect(host, keys))]
    return found


def _host_key_defect(host: str, keys: Mapping[str, Any]) -> str | None:
    """Why *host*'s declared key is malformed; ``None`` for a key line or the not-yet-filled placeholder."""
    if keys.get(host) == remote.HOST_KEY_UNFILLED:
        return None  # accepted here, refused by name where it is used
    try:
        remote.host_key_line(f'check@{host}', keys)
    except remote.HostKeyUndeclared as refused:
        return str(refused)
    return None


def _bridge(table: Mapping[str, Any], where: str) -> list[str]:
    bridge = table.get('bridge')
    if not isinstance(bridge, dict):
        return []
    found = _typed(bridge, BRIDGE, f'{where}.bridge')
    hpc = bridge.get('hpc')
    if isinstance(hpc, dict):
        found += (defects := _typed(hpc, BRIDGE_HPC, f'{where}.bridge.hpc', RENAMED['bridge.hpc']))
        if 'cadence' in hpc and not defects:
            seconds = parse(f'{where}.bridge.hpc.cadence', hpc['cadence'], 'duration')
            if not CADENCE_BOUNDS[0] <= seconds <= CADENCE_BOUNDS[1]:
                found.append(f'{where}.bridge.hpc.cadence = "{hpc["cadence"]}" must be 1 h..168 h')
    return found


def _cap_defects(table: Mapping[str, Any], where: str) -> list[str]:
    cap = table.get(SESSION_WORKTREES)
    if isinstance(cap, int) and not isinstance(cap, bool) and cap < 1:
        return [f'{where}.{SESSION_WORKTREES} = {cap} must be a positive count of worktrees']
    return []


def _shape(table: Mapping[str, Any], where: str) -> list[str]:
    """Defects of one ``[dev]`` table (host or family) by itself."""
    found = [f'{where}: {said}' for said in family().refusals('field', table, '[dev]')]
    live = {key: value for key, value in table.items() if family().refusal('field', key, '[dev]') is None}
    found += _typed(live, SCHEMA, where) + _cap_defects(table, where)
    hpc = table.get('hpc', [])
    if not (isinstance(hpc, list) and all(isinstance(role, str) and role for role in hpc)):
        found.append(f'{where}.hpc must list account role names (e.g. ["research"]), or be [] for none')
    found += _named_lists(table, 'forges', where, 'account names')
    helpers = table.get('helpers') if isinstance(table.get('helpers'), dict) else {}
    found += [
        f'{where}.helpers.{host} {helper!r} is not one of {list(HELPERS)}'
        for host, helper in helpers.items()
        if helper not in HELPERS
    ]
    found += _bridge(table, where)
    if 'hooks' in table and table['hooks'] not in HOOK_MODES:
        found.append(f'{where}.hooks {table["hooks"]!r} is not one of {list(HOOK_MODES)}')
    if 'channels' in table:
        found += channel_defects(table['channels'], f'{where}.channels')
    if 'client_keys' in table:
        found += clientkeys.defects(table['client_keys'], f'{where}.client_keys')
    if table.get('operates_servers') is False and 'client_keys' in table:
        found.append(
            f'{where}.operates_servers = false declares this machine joins no server; its client_keys '
            'would admit it to them: keep one of the two'
        )
    if isinstance(table.get('servers'), dict):
        found += devservers.defects(table['servers'], f'{where}.servers')
    reach = table.get('forge_reach', list(FORGE_REACH[:1]))
    if not (isinstance(reach, list) and reach and len(set(reach)) == len(reach) and set(reach) <= set(FORGE_REACH)):
        found.append(f'{where}.forge_reach must list, once each and in preference order, some of {list(FORGE_REACH)}')
    found += [f'{where}.hpc_reach.{cluster} = {by!r} must be one of {list(HPC_REACH)}'
              for cluster, by in _table(table, 'hpc_reach').items() if by not in HPC_REACH]  # fmt: skip
    found += [f'{where}.{key} must be a non-empty name with no "@" or space' for key in ('hostname',)
              if isinstance(table.get(key), str) and not _NAME.fullmatch(table[key])]  # fmt: skip
    found += _named_lists(table, 'detect', where, 'glob patterns')
    found += _resources(table, where)
    vendors = table.get('vendors') if isinstance(table.get('vendors'), dict) else {}
    for name, vendor in vendors.items():
        if isinstance(vendor, dict):
            features = {k: v for k, v in vendor.items() if isinstance(v, dict) and k != 'in_use'}
            found += _typed({k: v for k, v in vendor.items() if k not in features}, VENDOR, f'{where}.vendors.{name}')
            found += [line for feature, row in features.items()
                      for line in _typed(row, VENDOR_FEATURE, f'{where}.vendors.{name}.{feature}')]  # fmt: skip
        else:
            found.append(f'{where}.vendors.{name} must be a table')
    return found


_NAME: Final = re.compile(r'[^@\s]+')


def _leaves(table: Mapping[str, Any], prefix: str = '') -> Iterator[tuple[str, Any]]:
    for key, value in table.items():
        if isinstance(value, Mapping):
            yield from _leaves(value, f'{prefix}{key}.')
        else:
            yield f'{prefix}{key}', value


def _restated(host: Mapping[str, Any], family: Mapping[str, Any]) -> list[str]:
    """Leaves *host* shares with *family*: any of them, but an :data:`OVERRIDABLE` one only when its value is equal."""
    ours, theirs = dict(_leaves(host)), dict(_leaves(family))
    overridable = tuple(f'dev.{key}.' for key in OVERRIDABLE)
    scalars = {f'dev.{key}' for key in OVERRIDABLE}
    return sorted(key for key in ours.keys() & theirs.keys()
                  if not (key.startswith(overridable) or key in scalars) or ours[key] == theirs[key])  # fmt: skip


def _raised(host: Mapping[str, Any], family: Mapping[str, Any]) -> list[str]:
    """A :data:`LOWER_ONLY` cap the host declares above the family's."""
    return [f'[dev].{key} = {host[key]} exceeds the family cap {family[key]} (family.toml); a host may only lower it'
            for key in LOWER_ONLY if isinstance(host.get(key), int) and isinstance(family.get(key), int)
            and host[key] > family[key]]  # fmt: skip


def check(host: Mapping[str, Any], family: Mapping[str, Any] | None = None) -> list[str]:
    """Defects of a development host file against the family: ``[dev]`` shape, a restated family key, a gap."""
    shared = family or {}
    found = _shape(host.get('dev', {}), '[dev]')
    found += [f'[dev].{key} is the family default profile; it lives in family.toml' for key in FAMILY_ONLY
              if key in host.get('dev', {})]  # fmt: skip
    restated = _restated(host, shared)
    found += [f'{key} restates the family file; it lives there once' for key in restated]
    found += _raised(host.get('dev', {}), shared.get('dev', {}))
    merged = {**shared.get('dev', {}), **host.get('dev', {})}
    clusters = shared.get('hpc', {}).get('clusters', {})
    found += [f'[dev].hpc_reach.{name} names no family [hpc.clusters] cluster; declared: {sorted(clusters)}'
              for name in _table(host.get('dev', {}), 'hpc_reach') if name not in clusters]  # fmt: skip
    found += [f'[dev].{key} is required (host or family file)' for key in REQUIRED if key not in merged]
    found += capability_seat_refusals(host)
    return found + allocation.key_refusals(host)


def capability_seat_refusals(host: Mapping[str, Any]) -> list[str]:
    """Each ``[capabilities.<name>] seats`` of a development host file, refused with its move (D243, no compatibility).

    A software seat lives under ``[dev.vendors.<vendor>]`` (a sub-feature as ``[dev.vendors.<vendor>.<name>]``); the
    render writes its ``[capabilities.<name>]`` row. A capability without seats (a marker) is not a seat.
    """
    return [
        f'[capabilities.{name}] seats is a software seat read from [dev.vendors.<vendor>] only (D243, no compatibility '
        f'path).\nDoor: move it to [dev.vendors.{name}] seats, or to its vendor sub-feature '
        f'[dev.vendors.<vendor>.{name}] seats (with its in_use), and drop the [capabilities.{name}] table'
        for name, row in _table(host, 'capabilities').items()
        if isinstance(row, dict) and 'seats' in row
    ]


def check_family(family: Mapping[str, Any]) -> list[str]:
    """Defects of the family file's ``[dev]`` by itself, and a key only a host may declare."""
    dev = family.get('dev', {})
    host_only = [f'[dev].{key} is one machine fact; it lives in that host file' for key in HOST_ONLY if key in dev]
    found = host_only + _shape(dev, '[dev]')
    default = dev.get('default')
    if isinstance(default, dict):
        nested = [key for key in (*FAMILY_ONLY, *HOST_ONLY) if key in default]
        found += [f'[dev].default.{key} may not be declared in the default profile' for key in nested]
        found += _shape({k: v for k, v in default.items() if k not in nested}, '[dev].default')
    return found + allocation.key_refusals(family)


def app_tables(family: Mapping[str, Any]) -> tuple[str, ...]:
    """The consumer tables the family opens in every host and account file (``[dev] apps``, family-only).

    A consumer application reads its own machine facts from a table named after it (e.g. ``[<app>.core]``); the
    family names those applications ONCE, so a host file may carry ``[<app>]`` without this kit knowing the app.
    """
    apps = family.get('dev', {}).get('apps', [])
    return tuple(name for name in apps if isinstance(name, str))


def hpc_reach(dev: Mapping[str, Any]) -> list[str]:
    """The account roles this machine may reach -- rendered as the machine file's ``[hpc] reach``; none undeclared."""
    return list(dev.get('hpc', []))


def usable(dev: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """The cores and memory (bytes) this user may use: a shared box's fixed allotment, else the box's own.

    ``None`` means SIZE FROM THE LIVE FIGURES at run time: a shared box with no fixed allotment (``cpu_share =
    "session-fair"``, memory shared without a cap) is never sized from its declared total.
    """
    resources = dev.get('resources', {})
    cores, memory = ('allotted_cores', 'allotted_memory') if resources.get('shared') else ('cores', 'memory')
    size = resources.get(memory)
    return resources.get(cores), None if size is None else int(parse(f'[dev.resources] {memory}', size, 'size'))


def declared_channels(live: Mapping[str, Any] | None = None) -> dict[str, str]:
    """Return this machine's session channels: source -> the user whose messages through it ARE the machine's user.

    Read from the machine file's ``[agent] channels`` (the render of the effective ``[dev] channels``: the family's
    under the host's). Empty when none is declared: an undeclared channel or user carries no authority.

    Raises:
        ValueError: the table is not non-empty source strings to non-empty user strings -- never read past.

    """
    channels = (machineconfig.machine() if live is None else live).get(CHANNELS_TABLE, {}).get('channels', {})
    if defects := channel_defects(channels, f'[{CHANNELS_TABLE}].channels'):
        raise ValueError('; '.join(defects))
    return dict(channels)


def _table(table: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """*table*'s *key* when it is a table, else empty (its type is refused by :func:`_typed`)."""
    value = table.get(key)
    return value if isinstance(value, dict) else {}

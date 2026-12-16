"""A DEVELOPMENT machine is declared like a server, and its machine file is a RENDER of the declaration.

The config-source repository (``[ops.config] source``) holds the family file and one host file per machine. Three
layers, one way, each fact in one place:

1. FAMILY (``family.toml``): every fact all machines share -- machine-file tables as they are read
   (``[hpc]``, ``[ai_lab]``, ``[consent]``, ``[breakglass]``, ``[ssh]`` ...) and the shared ``[dev]`` keys;
2. HOST (``hosts/<name>.toml``): one machine's facts -- ``[dev]`` and the :data:`MACHINE_TABLES` it reads; for an
   HPC ACCOUNT (``hosts/<cluster>-<user>.toml``, :mod:`dev_lab.dev.accounthost`) its own ``[deploy]``,
   ``[schedule]``, ``[hpc.paging]`` and ``[capabilities]``, with ``[deploy] role`` derived from its family grant.
   A host of a class names its family profile, ``profile = "<name>"``: the tables its class shares
   (``[dev.vendors.*]``, ``[capabilities.*]``, ``[writeroots]``) are read from ``[profiles.<name>]`` under the host
   file, never restated in it (:func:`dev_lab.dev.devprofile.with_profile`);
3. LOCAL: what stays on the machine -- every table of the live file neither layer declares (``[repos]`` paths,
   personal ``[user]`` preferences), preserved by the render, never invented. Credentials are in no layer: a path
   may be declared, a value never.

A host file restating a family key is refused (:func:`check`). ``[dev]`` (:data:`SCHEMA`): ``hpc``
(the account roles the machine may reach, rendered as ``[hpc] reach``), ``ref`` (the dev-lab ref followed),
``forges`` (forge host -> account names), ``os``,
``resources`` (:data:`RESOURCES`; :func:`usable` is the part this user holds), ``vendors.<name>`` (:data:`VENDOR`),
``detect`` (vendor -> install-home glob patterns, family-wide),
``channels`` (session channel source -> user, the family's under the host's; rendered as ``[agent] channels``, read by
:func:`.devschema.declared_channels`). ``[dev]`` is not rendered itself; a vendor's ``seats > 0`` renders as
``[capabilities.<vendor>] seats`` (a sub-feature ``[dev.vendors.<vendor>.<name>]`` as ``[capabilities.<name>]``,
``in_use`` carried; :func:`seat_rows`), its one consumer-facing copy: a host file's own ``[capabilities.<name>] seats``
is refused (D243, :func:`dev_lab.dev.devschema.capability_seat_refusals`).

Install homes are found ON each machine: ``detect`` globs the family's patterns locally and prints the host-file
lines to propose through a pull request, and ``vendor-row`` (:mod:`dev_lab.dev.vendorrow`) writes a
USER-CONFIRMED location row on a config-source branch for its pull request; a
vendor with seats and no ``home`` is named by the drift notice.

A machine with no host file renders the family's ``[dev.default]`` instead, stamped ``[devhost] unmanaged``
(:mod:`dev_lab.dev.devprofile`); ``[dev] bridge.hpc`` renders as ``[bridge.hpc]``, ``[dev] hooks`` as
``[devhost] hooks``.

:func:`render` = family ⊕ host ⊕ local, with a header naming the sources and their digests and a ``[devhost]``
table naming the host and the clone. :func:`drift` compares the live file with that render, and its ``[repos]
dev-lab`` checkout's branch with ``ref``; the ``SessionStart`` notice (:func:`notice`) runs it with no network.
``session-start`` is that notice's ONE trigger, wired once per session (:data:`dev_lab.dev.agent_wiring.WIRING`):
machine-file drift and an unfilled install home cannot change within a turn, so no ``Stop`` re-reads them.

``python -m dev_lab.dev.devhost bringup --check`` -- the ONE preflight of a new or migrated workstation
(:mod:`dev_lab.dev.bringup`): every wall with its door, and which doors then spend a code;
``python -m dev_lab.dev.devhost drift [--from CLONE]`` -- read only, exit 1 on drift: each drifted KEY with the layer
owning it and that layer's door, then the family-repo census (:func:`dev_lab.dev.familyrepos.census`);
``python -m dev_lab.dev.devhost local set|unset <table>.<key> [value]`` -- the ONE door into the local layer
(``[repos]``, ``[user]``): it refuses a rendered table, backs the file up, re-renders and prints what changed. Every
other write is refused by MACHINE-FILE-IS-RENDERED (:mod:`dev_lab.dev.machineguard`);
``python -m dev_lab.dev.devhost render --host NAME --from CLONE [--write]`` -- prints the render; ``--write``
refuses a render that does not parse, else backs the live file up under the output tree and replaces it. The source
must be a main clone: a worktree or a detached HEAD is refused (:func:`source_refusal`); a preview (no ``--write``)
reads any checkout and names the draft's branch and sha as NOT main (:func:`preview_note`), and the render records the
commit it was made from as ``[devhost] source_sha``. At session start :func:`stale_render` compares the header's
digests and ``source_sha`` with the clone here -- cheap, no render -- and names ``render --host <H> --write``.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from lab_commons import config as machineconfig
from lab_commons.log import emit

from dev_lab.dev import (
    accounthost,
    bringup,
    devchannels,
    devhostadmit,
    devprofile,
    devservers,
    familyrepos,
    forgecredential,
    forgeenroll,
    tomlleaves,
    uvpin,
    vendordetect,
    vendorrow,
    volumefloor,
)
from dev_lab.dev._devhost_cli import parser
from dev_lab.dev._devhost_layers import family_facts_stay_home
from dev_lab.dev._machinefile import dumps, merged
from dev_lab.dev.backedup import backups_dir, replace_backed_up
from dev_lab.dev.checkout import git_out
from dev_lab.dev.devdeclared import NATIVE_BUILD_ENV, OWN_TABLE, PERSIST, declared, declared_by, layered
from dev_lab.dev.devprofile import merge
from dev_lab.dev.devschema import CHANNELS_TABLE, hpc_reach
from dev_lab.dev.harness import context
from dev_lab.dev.hpcaccount.grantslice import Unreadable, read_machine
from dev_lab.dev.vendorhome import fill_remedy, unfilled
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'LOCAL_DOOR',
    'MAIN_CLONE_DOOR',
    'RENDER_DOOR',
    'SOURCE_SHA',
    'drift',
    'host_file',
    'local_set',
    'main',
    'notice',
    'preview_note',
    'render',
    'seat_rows',
    'source_refusal',
    'stale_reach_door',
    'stale_render',
]

#: A key one side lacks (``None`` is not a TOML value, but a sentinel says so outright).
_ABSENT: Final = object()


def _read(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding='utf-8'))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def host_file(host: str) -> str:
    """Where *host*'s declaration lives in the config source, relative to its root."""
    return f'hosts/{host}.toml'


def _sources(clone: Path, host: str) -> tuple[Path, Path]:
    return clone / 'family.toml', clone / host_file(host)


def _reach_of(name: str, parsed: Mapping[str, Any], family: Mapping[str, Any]) -> dict[str, str]:
    """A parsed host file's ``[dev] hpc_reach``; an account reaches its own grant's cluster directly (it runs there)."""
    if accounthost.is_account(parsed):
        cluster = (accounthost.grant_of(name, family) or {}).get('cluster')
        return {cluster: 'direct'} if cluster else {}
    return dict(parsed.get('dev', {}).get('hpc_reach', {}))


def cluster_reach(clone: Path, own: Mapping[str, str], family: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The machine file's ``[hpc.cluster_reach]``: per cluster *own* names, how it is reached, and the direct hosts.

    The direct hosts are every host file declaring the cluster ``direct``. Read by
    :func:`lab_commons.hpc.reach.require` before every ssh to a login host (user ruling 2026-11-27).
    """
    hosts = {path.stem: _read(path) for path in sorted((clone / 'hosts').glob('*.toml'))}
    direct = {name: _reach_of(name, parsed, family) for name, parsed in hosts.items() if 'dev' in parsed}
    return {
        cluster: {'reach': by, 'direct': [name for name, reach in direct.items() if reach.get(cluster) == 'direct']}
        for cluster, by in own.items()
    }


def _host_render_door(host: str, source: str | None = None) -> str:
    """The door that re-renders *host*'s machine file (from *source* when named), the one copy of its spelling."""
    origin = f' --from {source}' if source else ''
    return f'{running_interpreter()} -m dev_lab.dev.devhost render --host {host}{origin} --write'


def stale_reach_door(own: Mapping[str, Any], clusters: list[str]) -> str | None:
    """The render door when the machine file lacks *clusters*' reach that its config source declares, else ``None``.

    *own* is the machine file's ``[devhost]``: the host file it names declaring every cluster's ``[dev] hpc_reach``
    makes the machine file a stale render; no source here, or one lacking a cluster, is ``None``.
    """
    host, source = own.get('host'), own.get('source')
    if not host or not source or not (path := Path(source) / host_file(host)).is_file():
        return None
    try:
        declared_reach = _reach_of(host, _read(path), _read(Path(source) / 'family.toml'))
    except OSError, tomllib.TOMLDecodeError:
        return None
    if not set(clusters) <= set(declared_reach):
        return None
    return _host_render_door(host, source)


def seat_rows(vendors: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The ``[capabilities.<name>]`` rows *vendors* render: each vendor and sub-feature with ``seats > 0`` (D243).

    A row carries ``seats`` and, when declared, ``in_use``; a sub-feature (a table under the vendor) is named alone.
    """
    rows: dict[str, dict[str, Any]] = {}
    for name, vendor in vendors.items():
        if not isinstance(vendor, Mapping):
            continue
        tables = {name: vendor} | {k: v for k, v in vendor.items() if isinstance(v, Mapping) and k != 'in_use'}
        for row_name, row in tables.items():
            if row.get('seats'):
                rows[row_name] = {'seats': row['seats']} | ({'in_use': row['in_use']} if 'in_use' in row else {})
    return rows


def render(clone: Path, host: str, live: Mapping[str, Any]) -> str:
    """The machine file for *host*: family ⊕ host (``[dev]`` aside) ⊕ the *live* file's local-only tables."""
    family_file, host_file = _sources(clone, host)
    family = _read(family_file)
    parsed, unmanaged = devprofile.host_declaration(clone, host)
    layered = merge({k: v for k, v in family.items() if k != 'dev'}, {k: v for k, v in parsed.items() if k != 'dev'})
    seats = seat_rows(parsed.get('dev', {}).get('vendors', {}))
    layered = merge(layered, {'capabilities': seats} if seats else {})
    layered = merge(layered, {'hpc': {'reach': hpc_reach(parsed.get('dev', {}))}} if 'hpc' in layered else {})
    reach = cluster_reach(clone, _reach_of(host, parsed, family), family) if 'hpc' in layered else {}
    layered = merge(layered, {'hpc': {'cluster_reach': reach}} if reach else {})
    layered = merge(layered, accounthost.derived(host, family) if accounthost.is_account(parsed) else {})
    if accounthost.is_account(parsed) and 'repos' in parsed['deploy']:  # each row naming a family repo, whole
        layered = merge(layered, {'deploy': {'repos': accounthost.resolved_repos(parsed['deploy'], family)}})
    if not accounthost.is_account(parsed):
        dev = declared(host_file, family_file)
        layered = merge(layered, devprofile.bridge_tables(dev, live))
        layered = merge(layered, {OWN_TABLE: {'hooks': dev['hooks']}} if 'hooks' in dev else {})
        layered = merge(layered, {CHANNELS_TABLE: {'channels': dev['channels']}} if dev.get('channels') else {})
        layered = merge(layered, {OWN_TABLE: {'forge_reach': dev['forge_reach']}} if 'forge_reach' in dev else {})
        layered = merge(layered, {OWN_TABLE: {k: dev[k] for k in ('uv_cache', PERSIST) if k in dev}})
        layered = merge(
            layered, {OWN_TABLE: {NATIVE_BUILD_ENV: dev[NATIVE_BUILD_ENV]}} if NATIVE_BUILD_ENV in dev else {}
        )
        layered = merge(layered, {OWN_TABLE: {uvpin.DECLARED: dev[uvpin.DECLARED]}} if uvpin.DECLARED in dev else {})
        if (
            not unmanaged and devservers.joins(dev) and (servers := dev.get(devservers.KEY))
        ):  # a registered workstation operates them all
            layered = merge(layered, {devservers.TABLE: devservers.rows(clone, servers)})
    shared = {k: v for k, v in family.items() if k != 'dev'}
    layered = family_facts_stay_home(layered, shared, clone, door=RENDER_DOOR)
    # a local table never holds a family table: an older render's copy of one is dropped, not kept as local
    local = {k: v for k, v in live.items() if k not in layered and k not in shared and k != OWN_TABLE}
    if accounthost.is_account(parsed):  # an account table is its layer's: a stale copy (a research [schedule]) drops
        local = {k: v for k, v in local.items() if k not in accounthost.TABLES}
    own = {'host': host, 'source': clone.resolve().as_posix()}  # absolute: never the reader's CWD (#556)
    own |= {SOURCE_SHA: sha} if (sha := _head(clone)) else {}  # what stale_render compares with the clone's HEAD
    own |= {devprofile.UNMANAGED: host} if unmanaged else {}
    own = {OWN_TABLE: {**layered.pop(OWN_TABLE, {}), **own}}
    declaration = 'is the family default (unmanaged)' if unmanaged else f'sha256:{_digest(host_file)}'
    header = (
        f'# RENDERED by python -m dev_lab.dev.devhost render --host {host}: edit the sources, not this file.\n'
        f'# family.toml sha256:{_digest(family_file)}; hosts/{host}.toml {declaration}; '
        f'this machine keeps {sorted(local)}.\n\n'
    )
    return header + dumps({**layered, **local, **own})


#: The ``[devhost]`` key recording the config-source commit a render was made from.
SOURCE_SHA: Final = 'source_sha'

#: Where a render's source must come from, and how to make one (named by every refusal of a source).
MAIN_CLONE_DOOR: Final = (
    'render from a hosts-config main clone with main checked out and fetched '
    '(git -C <clone> switch main && git -C <clone> pull --ff-only), then '
    f'{running_interpreter()} -m dev_lab.dev.devhost render --host <machine> --from <clone> --write'
)


def _head(clone: Path) -> str | None:
    """The commit *clone* has checked out; ``None`` when it is not a git checkout."""
    if not (clone / '.git').exists():
        return None
    return (git_out(clone, 'rev-parse', 'HEAD') or '').strip() or None


def source_refusal(clone: Path) -> str | None:
    """Why *clone* may not be a render's source -- a worktree or a detached HEAD -- else ``None``.

    A worktree or a detached HEAD does not follow main: hosts-config pull requests merged after it was made never
    reach a machine rendered from it (a machine rendered from a detached worktree, 2026-12-07).
    """
    dot_git = clone / '.git'
    if dot_git.is_file():
        return f'{clone.as_posix()} is a worktree (.git is a file): it does not follow main -- {MAIN_CLONE_DOOR}'
    if dot_git.is_dir() and git_out(clone, 'symbolic-ref', '-q', 'HEAD') is None:
        return f'{clone.as_posix()} is on a detached HEAD: it does not follow main -- {MAIN_CLONE_DOOR}'
    return None


def preview_note(clone: Path) -> str:
    """The one line a preview of a draft *clone* (a worktree or detached HEAD) says: its branch and sha, NOT main."""
    branch = (git_out(clone, 'symbolic-ref', '-q', '--short', 'HEAD') or '').strip() or 'a detached HEAD'
    return (
        f'previewed draft {branch} at {_head(clone)} from {clone.as_posix()} -- this is NOT main; '
        '--write renders only from a main clone'
    )


def _branch(checkout: str) -> str | None:
    return (git_out(Path(checkout), 'symbolic-ref', '--short', 'HEAD') or '').strip() or None


def drift(live: Mapping[str, Any], clone: Path | None = None) -> list[str]:
    """Where the *live* machine file departs from its render, and its dev-lab checkout from the declared ref.

    Rendered from *clone* when given, else from the live ``[devhost] source`` -- which may name a path of another
    machine: a source that is not a clone here is one drift line naming ``--from``, never a crash.
    """
    own = live.get(OWN_TABLE, {})
    if not own.get('host') or not (clone or own.get('source')):
        return []
    clone, host = clone or Path(own['source']), own['host']
    if not (clone / 'family.toml').is_file():
        return [f'the config source {clone.as_posix()} is not a clone here: name one with drift --from <clone>']
    try:
        text = render(clone, host, live)
    except (LookupError, TypeError, ValueError) as unrenderable:  # a wall is a drift line with its door, not a crash
        return [f'the machine file cannot be rendered: {unrenderable}']
    rendered, have = tomlleaves.leaves(tomllib.loads(text)), tomlleaves.leaves(live)
    found = [
        f'{tomlleaves.dotted(path)} is {"absent" if path not in have else "not the render"} -- '
        f'{_owner(path, clone, host)}'
        for path in sorted(set(rendered) | set(have))
        if rendered.get(path, _ABSENT) != have.get(path, _ABSENT)
    ]
    family_file, own_file = _sources(clone, host)
    dev = declared(own_file, family_file)
    if names := unfilled(dev):
        found.insert(0, fill_remedy(names))
    found += familyrepos.census(layered(live))
    found += forgecredential.drift(dev)
    checkout = live.get('repos', {}).get('dev-lab')
    if (want := dev.get('ref')) and checkout and (on := _branch(checkout)) not in {want, None}:
        found.append(f'the dev-lab checkout is on {on!r}, declared ref {want!r}')
    return found


def _owner(path: tuple[str, ...], clone: Path, host: str) -> str:
    """The layer owning the key at *path*, and that layer's door."""
    if path[0] == OWN_TABLE:
        return f'the render itself: {RENDER_DOOR}'
    edit = f'change it there through its pull request, then {RENDER_DOOR}'
    if path[0] == devservers.TABLE:
        return f'family layer (family.toml [dev] {devservers.KEY}, rendered): {edit}'
    family_file, own_file = _sources(clone, host)
    for layer, source in (('host', own_file), ('family', family_file)):
        tables = {k: v for k, v in (_read(source) if source.is_file() else {}).items() if k != 'dev'}
        if any(path[: len(key)] == key or key[: len(path)] == path for key in tomlleaves.leaves(tables)):
            return f'{layer} layer ({source.relative_to(clone).as_posix()}): {edit}'
    if path[0] in _layered(clone, host):
        return f'host layer ({host_file(host)} [dev], rendered): {edit}'
    return f'local layer: {LOCAL_DOOR}'


def _layered(clone: Path, host: str) -> set[str]:
    """The tables the family and host layers render; every other table is local.

    Asked of the LAYERS alone: a local value a layer reads (the bridge's ``[repos] dev-lab``) is stood in for, so the
    question never refuses for the very local key ``local set`` is about to supply (2026-11-20).
    """
    stand_in = {familyrepos.LOCAL_TABLE: {devprofile.BRIDGE_CHECKOUT: '/dev-lab'}}
    family = {k for k in _read(_sources(clone, host)[0]) if k != 'dev'}
    return (set(tomllib.loads(render(clone, host, stand_in))) | family) - {OWN_TABLE, familyrepos.LOCAL_TABLE}


#: The render header's digest line (:func:`render`): family.toml's, then the host file's or "the family default".
_HEADER: Final = re.compile(
    r'^# family\.toml sha256:(?P<family>[0-9a-f]+); hosts/(?P<host>[^/\s]+)\.toml '
    r'(?:sha256:(?P<own>[0-9a-f]+)|is the family default)',
    re.MULTILINE,
)


STALE_REFUSES = (
    'until re-rendered, every reader of the machine file sees the old family keys: Oracle uploads refuse '
    '(ORACLE-CAPACITY on a renamed [storage] key), as does any check reading a key the family file moved'
)
"""What refuses while a render is stale (v1 c165917: uploads refused for hours on a renamed ``[storage]`` key)."""


def stale_render(text: str) -> list[str]:
    """One ``HOST-CONFIG STALE`` line when the sources moved since the machine file *text* was rendered; else ``[]``.

    CHEAP, so session start always says it (2026-12-08: a stale render on two workstations was noticed only when a
    refusal tripped): the header's family.toml and host-file digests against the clone's files, then ``[devhost]
    source_sha`` against the clone's HEAD -- two hashes and one local git read, no render and no network. A source that
    is not a clone here is :func:`drift`'s to name.
    """
    found, own = _HEADER.search(text), tomllib.loads(text).get(OWN_TABLE, {})
    if found is None or not own.get('source') or not (clone := Path(own['source'])).joinpath('family.toml').is_file():
        return []
    host = found['host']
    own_file = clone / host_file(host)
    moved = [
        f'{name} changed since the render'
        for name, path, want in (('family.toml', clone / 'family.toml', found['family']), (host_file(host), own_file,
                                                                                          found['own']))
        if (want is None and path.is_file()) or (want is not None and (not path.is_file() or _digest(path) != want))
    ]  # fmt: skip
    if not moved and (recorded := own.get(SOURCE_SHA)) and (head := _head(clone)) and head != recorded:
        moved.append(f'rendered from {recorded[:12]}, the config source {clone.as_posix()} is now at {head[:12]}')
    door = _host_render_door(host)
    return [f'HOST-CONFIG STALE: {"; ".join(moved)} -- {STALE_REFUSES} -- re-render: {door}'] if moved else []


def notice(live: Mapping[str, Any] | None = None) -> str | None:
    """One SessionStart line when the machine file drifted from its render; else ``None`` (or not a render).

    A drift check that raises is SAID with its door, never a silent session start.
    """
    try:
        found = drift(machineconfig.machine() if live is None else live)
    except OSError, tomllib.TOMLDecodeError:
        return None
    except Exception as failed:  # noqa: BLE001 -- a notice that dies says nothing: the wall names itself instead
        return (f'HOST-CONFIG: the drift check failed ({type(failed).__name__}: {failed}); see it whole: '
                f'{running_interpreter()} -m dev_lab.dev.devhost drift')  # fmt: skip
    first = [line for line in found if line.startswith('install home not filled')]
    rest = [line for line in found if line not in first]
    lines = [f'HOST-CONFIG FIRST: {line}' for line in first] + bringup.stale_kit(live or machineconfig.machine())
    if host := devprofile.unmanaged(machineconfig.machine() if live is None else live):
        lines.insert(0, f'HOST-CONFIG FIRST: {devprofile.enrollment(host)}')
    if rest:
        drifted = '; '.join(rest)
        lines.append(f'HOST-CONFIG: the machine file drifted from its render: {drifted}. Re-render: {RENDER_DOOR}')
    return '\n'.join(lines) or None


#: The door that re-renders this machine's file from its recorded host and clone.
RENDER_DOOR: Final = f'{running_interpreter()} -m dev_lab.dev.devhost render --write'
#: The door that sets one key of the machine's own (local) layer.
LOCAL_DOOR: Final = f'{running_interpreter()} -m dev_lab.dev.devhost local set <table>.<key> <value>'


def _source(clone: Path | None, own: Mapping[str, Any]) -> Path | None:
    return clone or (Path(own['source']) if own.get('source') else None)


def _drift(path: Path, live: Mapping[str, Any], clone: Path | None) -> int:
    found = drift(live, clone)
    for line in found:
        emit(f'drift: {line}')
    if not found:
        emit(f'agrees: {path} is its render' if live.get(OWN_TABLE) else f'{path} is not a render')
    return 1 if found else 0


def _render_verb(args: argparse.Namespace, path: Path, live: Mapping[str, Any]) -> int:
    own = live.get(OWN_TABLE, {})
    host, clone = args.host or own.get('host') or platform.node(), _source(args.clone, own)
    if not host or clone is None:
        refused = (
            "render needs --from <the config source's checkout> (no [devhost] in the machine file): "
            'clone the config source as a family repo and set its path -- ' + familyrepos.SET_DOOR
        )
    else:
        refused = source_refusal(clone) if args.write else None
    if refused or clone is None:
        emit(f'refused: {refused}; {path} is unchanged', err=True)
        return 2
    try:
        text = render(clone, host, live)
    except (LookupError, TypeError) as undeclared:
        emit(f'refused: {undeclared}; declare it in the config source', err=True)
        return 2
    except ValueError as local:  # a local key the layers read is unset: its door is named, nothing is written
        emit(f'refused: {local}; {path} is unchanged', err=True)
        return 2
    if not (clone / host_file(host)).is_file():
        emit(f'render: {devprofile.enrollment(host)}', err=True)
    if names := unfilled(declared(clone / 'hosts' / f'{host}.toml', clone / 'family.toml')):
        emit(f'render: {fill_remedy(names)}', err=True)
    if not args.write:
        if source_refusal(clone):  # a preview reads a draft; only --write needs main
            emit(f'render: {preview_note(clone)}', err=True)
        emit(text)
        return 0
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as broken:
        emit(f'refused: the render of {host} is not TOML ({broken}); {path} is unchanged', err=True)
        return 2
    backups = args.backups or backups_dir()
    emit(f'rendered {path}; the previous file is {replace_backed_up(path, text, backups)}')
    return 0


def local_set(live: Mapping[str, Any], dotted: str, value: str | None) -> dict[str, Any]:
    """*live* with the LOCAL key ``<table>.<key>`` set to *value*; ``None`` removes it.

    Raises:
        ValueError: *dotted* is not ``<table>.<key>``; its table is rendered from the config source (a family or
            host table: change it there); or a ``[repos]`` value is not an absolute path.

    """
    table, _, key = dotted.partition('.')
    if not table or not key or '.' in key:
        msg = f'{dotted!r} is not <table>.<key>'
        raise ValueError(msg)
    own = live.get(OWN_TABLE, {})
    rendered = own.get('host') and own.get('source') and table in _layered(Path(own['source']), own['host'])
    if table == OWN_TABLE or rendered:
        msg = (f'[{table}] is rendered from the config source, not a local table: change it there (family.toml or '
               f'hosts/<machine>.toml) through its pull request, then {RENDER_DOOR}')  # fmt: skip
        raise ValueError(msg)
    if table == familyrepos.LOCAL_TABLE and value is not None and not Path(value).is_absolute():
        msg = f'[{table}] {key} = {value!r} must be an absolute path'
        raise ValueError(msg)
    changed = {name: dict(rows) if isinstance(rows, Mapping) else rows for name, rows in live.items()}
    rows = changed.setdefault(table, {})
    if value is None:
        rows.pop(key, None)
    else:
        rows[key] = value
    return changed


def _local_verb(args: argparse.Namespace, path: Path, live: Mapping[str, Any]) -> int:
    value = None if args.local_verb == 'unset' else args.value
    try:
        changed = local_set(live, args.key, value)
    except ValueError as refused:
        emit(f'refused: {refused}; {path} is unchanged', err=True)
        return 2
    table, _, key = args.key.partition('.')
    before = live.get(table, {}).get(key) if isinstance(live.get(table), Mapping) else None
    own = live.get(OWN_TABLE, {})
    if own.get('host') and own.get('source'):
        text = render(Path(own['source']), own['host'], changed)
    else:  # not a render: set the one key in the text, every other line kept
        text = merged(path.read_text(encoding='utf-8') if path.is_file() else '', {table: {key: value}})
    backups = args.backups or backups_dir()
    backup = replace_backed_up(path, text, backups)
    emit(f'local: [{table}].{key}: {before!r} -> {value!r} in {path}; the previous file is {backup}')
    return 0


def _session_start(path: Path, live: Mapping[str, Any]) -> int:
    """``session-start``: the session's machine notices, each said only when it applies; always 0."""
    own: Mapping[str, Any] = live.get(OWN_TABLE) or {}
    if where := familyrepos.notice():
        emit(where)  # every session starts knowing where the family's checkouts live
    if low := volumefloor.notice(Path.cwd()):
        emit(low)  # and whether its volume is under the [storage] floor (dev-lab#46)
    if pinned := uvpin.notice(Path.cwd(), context().uv_python, intended=str(own.get(uvpin.DECLARED, ''))):
        emit(pinned)  # an inherited UV_PYTHON the checkout refuses, before uv warns
    try:
        stale = stale_render(path.read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        stale = []
    for line in stale:
        emit(line)  # the cheap check first: it needs no render
    if said := notice(live):
        emit(said)
    return 0


def main(argv: list[str] | None = None) -> int:
    """The verbs: drift, render, detect, vendor-row, session-start, channels, use-store, enroll, admit, bringup."""
    args = parser(main.__doc__).parse_args(argv)
    path = args.machine or machineconfig.config_path()
    try:  # the render alone repairs the one old shape; every other verb names it and its door
        live = read_machine(path, repair=args.verb == 'render')
    except Unreadable as broken:
        emit(f'refused: {broken}', err=True)
        return 0 if args.verb == 'session-start' else 2
    if args.verb == 'session-start':
        return _session_start(path, live)
    plain = {
        'channels': lambda: devchannels.run(live),
        'drift': lambda: _drift(path, live, args.clone),
        'use-store': lambda: forgecredential.use_declared(declared_by(live.get(OWN_TABLE, {})), args.host),
        'bringup': lambda: bringup.main(live),
        'vendor-row': lambda: vendorrow.run(args),
        'admit': lambda: devhostadmit.run(args, live, live.get(OWN_TABLE, {})),
        'enroll': lambda: forgeenroll.run(args, live.get(OWN_TABLE, {}), declared_by(live.get(OWN_TABLE, {}))),
    }
    if args.verb in plain:
        return plain[args.verb]()
    if args.verb == 'local':
        return _local_verb(args, path, live)
    if args.verb == 'detect':
        return vendordetect.report(_source(args.clone, live.get(OWN_TABLE, {})))
    return _render_verb(args, path, live)


if __name__ == '__main__':
    raise SystemExit(main())

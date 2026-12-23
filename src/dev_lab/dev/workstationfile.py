"""WORKSTATION MACHINE FILE: the tables ``workstation deploy`` writes, and the roles that declare them.

A ``--role`` is a declared profile (:data:`ROLES`: its capabilities); ``template --role <role>`` prints the tables
it writes. The ``light`` role refuses every :data:`HEAVY` tool in ``--capabilities``. A deploy writes NO ``[serve]``
and removes one it finds: a workstation never serves a merge's parts (user ruling 2026-11-16,
:func:`dev_lab.dev.rolecheck.host_refusals`). The merge (:func:`machine_file`) keeps every other table, key
and comment, removes a RETIRED ``[capabilities.<name>]`` -- one naming a runtime
(:data:`~dev_lab.dev.forgereview_declared.FAMILY_RUNTIMES`, or a registry row whose remedy is
``[runtimes.<name>]``) is RENAMED in place, keys and comment kept, after a one-time ``<file>.lab-deploy.bak`` --
and under ``--dry-run`` prints the diff (each move named) without writing.
"""

from __future__ import annotations

import argparse
import shutil
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from lab_commons.box.heavy import CAPABILITY
from lab_commons.box.machine import provided, withheld
from lab_commons.compute.durable import durable_text
from lab_commons.compute.serves import SERVE_TABLE
from lab_commons.compute.toolchecks import CHECKS
from lab_commons.config import config_path
from lab_commons.hpc.retired import RETIRED
from lab_commons.log import emit

from dev_lab.dev._machinefile import diff, merged, renamed
from dev_lab.dev.forgereview_declared import FAMILY_RUNTIMES
from dev_lab.dev.forgereview_runtimes import DERIVED_RUNTIMES, RUNTIMES_TABLE

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_lab.dev.hpcaccount.steps import Step

__all__ = [
    'HEAVY',
    'JMAG_SOLVER_IMAGES',
    'ROLES',
    'WORKSTATION',
    'Role',
    'capabilities',
    'capability_tables',
    'deploy_tables',
    'machine_file',
    'role_refusal',
    'template',
]

#: The resource a developer workstation provides: the live checkout and the agent tooling its guards run on.
WORKSTATION: Final = 'workstation'

#: HEAVY COMPUTE: every presence-probed tool (:data:`lab_commons.compute.toolchecks.CHECKS`) its probe marks
#: ``heavy`` -- a vendor solver and its license seat. Derived, so a newly probed heavy tool needs no edit here; a
#: plain probed tool (ngspice, node) is not heavy.
HEAVY: Final = tuple(sorted(name for name, check in CHECKS.items() if check.heavy))


#: The images whose running count is the JMAG seats in use: ONE per solve. The solver kernel family as the
#: installation ships it (a downstream JMAG adapter, checked 2026-09-19 against
#: JMAG-Designer25.1). Not ``execsolver.exe`` -- it launches ``jam.exe``, so counting both counts one solve
#: twice -- and not ``scheduler.exe`` or ``designer.exe``: a seat is a SOLVE, never an open Designer (user
#: correction 2026-10-16).
JMAG_SOLVER_IMAGES: Final = ('jam.exe', 'jam_c.exe', 'jam_intel_mpi_b.exe', 'jam_intel_mpi_c.exe')


@dataclass(frozen=True)
class Role:
    """A declared workstation profile: what a deploy with ``--role`` writes into the machine file."""

    capabilities: tuple[str, ...]  # declared unless --capabilities names a subset
    refuses: tuple[str, ...]  # capabilities a deploy of this role refuses in --capabilities


#: THE ONE PLACE a workstation role is declared. ``light`` (user ruling 2026-10-28): never heavy compute -- a heavy
#: capability, and ``heavy_compute`` itself (D249: only a strong host runs it), is refused at deploy.
ROLES: Final = {'light': Role(capabilities=(WORKSTATION,), refuses=(*HEAVY, CAPABILITY))}


def capabilities(text: str) -> dict[str, dict[str, Any]]:
    """``--capabilities`` *text* (``name`` or ``name:seats``, comma-separated) as machine-file rows.

    A ``jmag`` row also counts its seats in use by :data:`JMAG_SOLVER_IMAGES`. A vendor tool without ``:<seats>``
    is refused here: the machine file would keep it WITHHELD (lab-commons ``withheld``), a row that lends nothing.
    """
    out: dict[str, dict[str, Any]] = {}
    for item in filter(None, (part.strip() for part in text.split(','))):
        name, _, seats = item.partition(':')
        if seats and not seats.isdigit():
            msg = f'--capabilities {item!r}: expected <name> or <name>:<seats>'
            raise argparse.ArgumentTypeError(msg)
        out[name] = {'seats': int(seats)} if seats else {}
        if name == 'jmag':
            out[name]['in_use'] = {'process': list(JMAG_SOLVER_IMAGES)}
    if undeclared := [why for name, facts in out.items() if (why := withheld(name, declared='seats' in facts))]:
        raise argparse.ArgumentTypeError('; '.join(undeclared))
    try:
        return provided(out)
    except ValueError as bad:
        raise argparse.ArgumentTypeError(str(bad)) from None


def capability_tables(capabilities: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The ``[capabilities.<name>]`` tables a deploy declaring *capabilities* writes."""
    return {f'capabilities.{name}': dict(facts) for name, facts in capabilities.items()}


def deploy_tables(capabilities: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """What a deploy merges: *capabilities*' tables, and ``[serve]`` deleted -- a workstation never serves one."""
    return {**capability_tables(capabilities), SERVE_TABLE: None}


def role_refusal(role: str, capabilities: Mapping[str, Any]) -> str | None:
    """Why *capabilities* break *role*'s profile: a heavy capability the role refuses."""
    if heavy := sorted(set(capabilities) & set(ROLES[role].refuses)):
        return f'the {role} role runs no heavy compute: drop {", ".join(heavy)} from --capabilities'
    return None


def template(role: str) -> str:
    """The machine-file tables ``deploy --role <role>`` writes, as TOML: the docs' template."""
    return merged('', capability_tables(capabilities(','.join(ROLES[role].capabilities))))


def _derived(data: Mapping[str, Any]) -> list[str]:
    """Every table *data* spells for a runtime no host declares (:data:`DERIVED_RUNTIMES`), either spelling."""
    tables = ('capabilities', RUNTIMES_TABLE)
    return [f'{t}.{n}' for n in sorted(DERIVED_RUNTIMES) for t in tables if n in data.get(t, {})]


def _retirements(text: str) -> tuple[str, dict[str, Any], list[str]]:
    """*text* with every RETIRED ``[capabilities.<name>]`` resolved: the text, the tables to drop, the moves made.

    No alias survives a deploy (:data:`lab_commons.hpc.retired.RETIRED`). A runtime's table (its name in
    :data:`FAMILY_RUNTIMES`, or its registry remedy ``[runtimes.<name>]``) holds where it lives, which only this
    host knows: renamed in place when ``[runtimes.<name>]`` is absent, else its keys carried there. Any other
    retired table is dropped, and so is a runtime no host declares any more (:data:`DERIVED_RUNTIMES`), under
    either table.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return text, {}, []  # the merge refuses the file by name
    declared, runtimes = data.get('capabilities', {}), data.get(RUNTIMES_TABLE, {})
    out: dict[str, Any] = dict.fromkeys(dropped := _derived(data))
    moves = [f'[{table}] dropped: {DERIVED_RUNTIMES[table.rpartition(".")[2]]}' for table in dropped]
    for name, facts in declared.items():
        if name in DERIVED_RUNTIMES:
            continue
        old, new = f'capabilities.{name}', f'{RUNTIMES_TABLE}.{name}'
        remedy = RETIRED.get(old)
        if name not in FAMILY_RUNTIMES and not (remedy or '').startswith(f'[{new}]'):
            if remedy is not None:
                out[old] = None
            continue
        moves.append(f'[{old}] -> [{new}]')
        if name not in runtimes:
            text = renamed(text, old, new)
            continue
        out[old] = None
        if isinstance(facts, dict) and facts:
            out[new] = dict(facts)
    return text, out, moves


def machine_file(step: Step, tables: Mapping[str, Mapping[str, Any]]) -> int:
    """Merge *tables* into this host's machine file (retirements first); 0 done or unchanged, 2 refused."""
    path = config_path()
    emit(f'[machine file] {path}')
    before = path.read_text(encoding='utf-8') if path.is_file() else ''
    moved, dropped, moves = _retirements(before)
    try:
        after = merged(moved, {**dropped, **tables})
    except ValueError as broken:
        emit(f'deploy refused: {path}: {broken}', err=True)
        return 2
    if after == before:
        emit('  already declares every table')
        return 0
    for move in moves:
        emit(f'  retired spelling moved: {move}')
    for line in diff(before, after, str(path)).splitlines():
        emit(f'  {line}')
    if step.dry:
        emit('  [dry-run] the diff above is not written')
        return 0
    backup = path.with_name(f'{path.name}.lab-deploy.bak')
    if moves and not backup.exists():
        shutil.copy2(path, backup)
        emit(f'  backed up to {backup}')
    durable_text(path, after)
    return 0

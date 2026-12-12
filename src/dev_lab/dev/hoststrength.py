"""A WEAK HOST TAKES NO NATIVE-HEAVY ITEM (user ruling 2026-12-06): a host declaring fewer than 8 physical cores.

Strength derives from the ONE source, the hosts-config host file's ``[dev.resources] cores`` (the clone this machine
file's ``[devhost] source`` names); nothing here declares a field of its own. A task seat ``<host>-<n>`` (``box-1``)
runs on ``<host>`` (:func:`host_of`).

NOT WEAK WHEN UNKNOWN: a host file without ``cores`` (a VM may declare only ``logical_cores``), a seat with no host
file and a machine with no hosts-config clone all count as strong -- the ruling names the declared physical cores, and
logical cores are not a substitute for them.

NATIVE-HEAVY: a module path is heavy (:func:`heavy`) when it is a Rust build (its first component ``rust``) or a
vendor run (a component ``vendor``/``vendors``/``jmag``); a task goal or backlog item title is heavy
(:func:`heavy_work`) when it matches :data:`HEAVY_WORK` -- the long solve a Python module path cannot show.

:func:`refuse_weak_heavy` is the wall the task ledger's seat/modules assignment (:mod:`dev_lab.dev.taskbatch`) hits;
on a weak host ``task next`` serves the next light item and refuses, naming the strong seats, only when none is left.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Final, cast

from lab_commons import config as machineconfig

from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.devdeclared import NATIVE_BUILD_ENV, OWN_TABLE

__all__ = ['HEAVY_WORK', 'WEAK_BELOW_CORES', 'cores_of', 'declares_build_profile', 'heavy', 'heavy_work', 'host_of',
           'hosts_clone', 'is_weak', 'native_build_held', 'refuse_weak_heavy', 'strength', 'strong_hosts',
           'strong_seats', 'weak_here']  # fmt: skip

#: A host declaring fewer physical cores than this is weak (user ruling 2026-12-06).
WEAK_BELOW_CORES: Final = 8
#: A task goal or backlog item title naming native-heavy work (case-insensitive): what a module path cannot show.
HEAVY_WORK: Final = re.compile(r'native build|cargo|maturin|long solve|jmag', re.IGNORECASE)
#: Path components that mark a vendor run.
_VENDOR: Final = frozenset({'vendor', 'vendors', 'jmag'})


def hosts_clone() -> Path | None:
    """The hosts-config clone this machine file was rendered from (``[devhost] source``), else ``None``."""
    own: object = machineconfig.machine().get(OWN_TABLE)
    source = cast('dict[str, object]', own).get('source') if isinstance(own, dict) else None
    return Path(source) if isinstance(source, str) and source else None


def host_of(seat: str) -> str:
    """The host a task seat runs on: ``weakhost-1`` -> ``weakhost``; a seat without a numeric suffix is its host."""
    head, sep, tail = seat.strip().rpartition('-')
    return head if sep and tail.isdigit() else seat.strip()


def cores_of(host: str) -> tuple[int | None, str]:
    """*host*'s declared physical cores and, when absent, why (no clone, no host file, no ``cores``)."""
    clone = hosts_clone()
    if clone is None:
        return None, 'no hosts-config clone'
    path = clone / 'hosts' / f'{host}.toml'
    if not path.is_file():
        return None, 'no host file'
    parsed: dict[str, Any] = tomllib.loads(path.read_text(encoding='utf-8'))
    cores: object = parsed.get('dev', {}).get('resources', {}).get('cores')
    return (cores, '') if isinstance(cores, int) else (None, 'no declared cores')


def is_weak(seat: str) -> bool:
    """Whether *seat*'s host declares fewer than :data:`WEAK_BELOW_CORES` cores; an undeclared host is not weak."""
    cores, _ = cores_of(host_of(seat))
    return cores is not None and cores < WEAK_BELOW_CORES


def strength(seat: str) -> str:
    """``weak (4 cores)``, ``strong (24 cores)`` or ``strong (<why unknown>)`` for *seat*."""
    cores, why = cores_of(host_of(seat))
    if cores is None:
        return f'strong ({why})'
    return f'{"weak" if cores < WEAK_BELOW_CORES else "strong"} ({cores} cores)'


def heavy(modules: Iterable[str]) -> list[str]:
    """The native-heavy ones of *modules*: a Rust build (under ``rust/``) or a vendor run (a vendor component)."""
    found: list[str] = []
    for module in modules:
        parts = [p for p in module.replace('\\', '/').split('/') if p]
        if parts and (parts[0] == 'rust' or _VENDOR & {p.lower() for p in parts}):
            found.append(module)
    return found


def strong_hosts() -> list[str]:
    """Every host whose hosts-config file declares at least :data:`WEAK_BELOW_CORES` cores, by name."""
    clone = hosts_clone()
    if clone is None or not (clone / 'hosts').is_dir():
        return []
    return sorted(p.stem for p in (clone / 'hosts').glob('*.toml') if (cores_of(p.stem)[0] or 0) >= WEAK_BELOW_CORES)


def weak_here(machine: str | None = None) -> str:
    """The refusal of a native build on this machine (or *machine*) when its host is weak, else ``''``.

    ``dep --bootstrap``/``--sync`` meets it before the native build's box claim (:mod:`dev_lab.dev.nativelane`): the
    Python-only env is still published and the native held back, as a source-only lane does.
    """
    if machine is None:
        from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only for this check

        machine = machine_name()
    cores, _ = cores_of(machine)
    if cores is None or cores >= WEAK_BELOW_CORES:
        return ''
    strong = ', '.join(strong_hosts()) or '(no strong host declared in hosts-config)'
    return (
        f'weak host: {machine} has {cores} physical cores < {WEAK_BELOW_CORES} (user ruling 2026-12-06), so its native '
        'build is held back before any disk reservation; the Python env is published.\nDoor: native evidence comes '
        f"from the forge's tests/rust part; push and read it (or move the work to a strong host: {strong})"
    )


def declares_build_profile(host: str) -> bool:
    """Whether *host*'s hosts-config file declares ``[dev] native_build_env``, its low-memory native build profile."""
    clone = hosts_clone()
    path = None if clone is None else clone / 'hosts' / f'{host}.toml'
    if path is None or not path.is_file():
        return False
    parsed: dict[str, Any] = tomllib.loads(path.read_text(encoding='utf-8'))
    return bool(parsed.get('dev', {}).get(NATIVE_BUILD_ENV))


def native_build_held(machine: str | None = None) -> str:
    """The refusal of a native BUILD on this machine (or *machine*), else ``''``.

    A weak host (:func:`weak_here`) builds native when its host file declares its low-memory build profile
    (``[dev] native_build_env``, amended D2 2026-12-08, user 2026-12-09): it is then only not ASSIGNED heavy items
    (``task next`` keeps :func:`weak_here`). Without the profile the refusal names that door too.
    """
    if machine is None:
        from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only for this check

        machine = machine_name()
    if not (weak := weak_here(machine)) or declares_build_profile(machine):
        return ''
    return (
        f'{weak}\nOr declare its low-memory build profile in hosts-config hosts/{machine}.toml: [dev] '
        f'{NATIVE_BUILD_ENV} = {{ CARGO_PROFILE_RELEASE_LTO = "thin", CARGO_BUILD_JOBS = "1", ... }}, render it and '
        'bootstrap again'
    )


def refuse_weak_heavy(seat: str, modules: Sequence[str], seats: Iterable[str]) -> None:
    """Refuse giving the weak-host *seat* any native-heavy module of *modules*; the door lists strong *seats*."""
    if not seat or not (loaded := heavy(modules)) or not is_weak(seat):
        return
    msg = (
        f'seat {seat} runs on a weak host ({strength(seat)}; weak is below {WEAK_BELOW_CORES} declared cores, user '
        f'ruling 2026-12-06) and refuses native-heavy work: {", ".join(loaded)} (a Rust build or a vendor run).\n'
        f'Door: reassign to a strong host -- task request seat <slug> <strong seat>, or open the task with --seat '
        f'<strong seat>; strong seats: {strong_seats(seats)}'
    )
    raise TaskRefused(msg)


def heavy_work(text: str) -> bool:
    """Whether a task goal or backlog item title *text* names native-heavy work (:data:`HEAVY_WORK`)."""
    return bool(HEAVY_WORK.search(text))


def strong_seats(seats: Iterable[str]) -> str:
    """The strong ones of *seats*, each with its strength, comma-joined; a placeholder when none is."""
    strong = sorted({s for s in seats if s and not is_weak(s)})
    return ', '.join(f'{s} [{strength(s)}]' for s in strong) or '(no strong seat in the ledger)'


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

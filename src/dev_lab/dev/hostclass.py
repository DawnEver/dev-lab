"""A HOST'S CLASS IS DERIVED, never declared (D243): ``light`` or ``strong``, from its declared ``[dev.resources]``.

THE THRESHOLDS (D247, user words "10cores 12GB"): a host is LIGHT when it declares fewer than
:data:`LIGHT_BELOW_CORES` physical ``cores`` OR less ``memory`` than :data:`LIGHT_BELOW_MEMORY`; otherwise STRONG.
They live here once. ``memory`` is a size (``"32 GiB"``, :mod:`lab_commons.quantity`); the threshold reads the same
unit the schema declares. The declaration is the hosts-config host file laid over its profile
(:func:`dev_lab.dev.devprofile.host_declaration`), from the clone this machine file's ``[devhost] source`` names.

DEMOTION ONLY (D247): ``[dev.resources] class = "light"`` (:data:`CLASS_KEY`) declares a strong host light. Any other
value -- a promotion -- is refused (:func:`class_defects`, :class:`PromotionRefused`) with its door: correct the
declared resources, or drop the key.

NOT LIGHT WHEN UNKNOWN: a host declaring neither figure, a seat with no host file and a machine with no hosts-config
clone count as strong; one declared figure below its threshold is enough for light. A host file that EXISTS and cannot
be read counts as light, named with its fault: a typo in it never lifts the limits its figures set. A task seat
``<host>-<n>`` (``box-1``) runs on ``<host>`` (:func:`host_of`).

CONSUMERS (the integrator's ruling: light hosts take light work only; heavy lanes go to strong hosts; a light host may
build native, never a heavy build): ``task next`` serves a light host the next light item and refuses, naming the
strong seats, when none is left (:mod:`dev_lab.dev._task_ready`); the ledger's seat/modules assignment
(:func:`refuse_light_heavy`); the bootstrap's native build (:func:`native_build_held`: a light host builds only under
its declared low-memory ``native_build_env``); the NO-LOCAL-HEAVY door names the strong hosts
(:mod:`dev_lab.dev.heavyguard`); a workstation deploy on a light host refuses every heavy tool
(:mod:`dev_lab.dev.workstation`).

HEAVY COMPUTE FOLLOWS THE CLASS (D249, lifting the 2026-11-26 rule for strong hosts): a strong host DERIVED from a
declared figure runs heavy compute (:func:`runs_heavy`, :func:`runs_heavy_resources`) -- the render writes its
``[capabilities.heavy_compute]`` (:data:`lab_commons.box.heavy.CAPABILITY`), the one machine fact the runtime refusal
(:func:`lab_commons.box.heavy.refusal`) and the NO-LOCAL-HEAVY row read; a light host, or one whose figures are
unknown, writes none and stays refused. The capability is derived, so a host file declaring it is refused
(:func:`heavy_capability_defects`).

HEAVY: a module path is heavy (:func:`heavy`) when it is a Rust build (its first component ``rust``) or a vendor run
(a component ``vendor``/``vendors``/``jmag``); a task goal or backlog item title is heavy (:func:`heavy_work`) when it
matches :data:`HEAVY_WORK` -- the long solve a Python module path cannot show.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast

from lab_commons import config as machineconfig
from lab_commons.box.heavy import CAPABILITY
from lab_commons.quantity import QuantityRefused, parse

from dev_lab.dev import devprofile
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.devdeclared import NATIVE_BUILD_ENV, OWN_TABLE
from dev_lab.dev.vendorseats import seat_rows

__all__ = ['CLASS_KEY', 'HEAVY_WORK', 'LIGHT', 'LIGHT_BELOW_CORES', 'LIGHT_BELOW_MEMORY', 'STRONG',
           'PromotionRefused', 'capability_rows', 'class_defects', 'class_of', 'declares_build_profile', 'derive',
           'describe', 'heavy',
           'heavy_capability_defects', 'heavy_work', 'host_class', 'host_of', 'hosts_clone', 'is_light', 'light_here',
           'native_build_held', 'refuse_light_heavy', 'runs_heavy', 'runs_heavy_resources',
           'strong_hosts', 'strong_seats']  # fmt: skip

#: A host declaring fewer physical cores than this is light (D247).
LIGHT_BELOW_CORES: Final = 10
#: A host declaring less memory than this is light (D247), a size in the schema's unit.
LIGHT_BELOW_MEMORY: Final = '12 GiB'
#: How :func:`_declaration` opens its reason for a host file that exists and cannot be read.
_UNREADABLE: Final = 'unreadable host file'
#: The two classes.
LIGHT: Final = 'light'
STRONG: Final = 'strong'
#: The ``[dev.resources]`` key demoting a strong host to light; its one admitted value is :data:`LIGHT`.
CLASS_KEY: Final = 'class'
#: A task goal or backlog item title naming native-heavy work (case-insensitive): what a module path cannot show.
HEAVY_WORK: Final = re.compile(r'native build|cargo|maturin|long solve|jmag', re.IGNORECASE)
#: Path components that mark a vendor run.
_VENDOR: Final = frozenset({'vendor', 'vendors', 'jmag'})
_RULING: Final = 'D247: light below 10 cores or 12 GiB'


class PromotionRefused(TaskRefused):
    """A ``[dev.resources] class`` other than ``light``: a class is derived, only ever demoted (D247)."""


def _memory(resources: Mapping[str, Any]) -> float | None:
    size = resources.get('memory')
    if size is None:
        return None
    try:
        return parse('[dev.resources] memory', size, 'size')
    except QuantityRefused, TypeError, ValueError:
        return None


def class_defects(resources: Mapping[str, Any], where: str = '[dev.resources]') -> list[str]:
    """Why *resources*' :data:`CLASS_KEY` is refused: any value but ``light`` is a promotion (D247)."""
    if CLASS_KEY not in resources or resources[CLASS_KEY] == LIGHT:
        return []
    refused = (
        f'{where}.{CLASS_KEY} = {resources[CLASS_KEY]!r} is refused: a host class is derived from the declared cores '
        f'and memory ({_RULING}) and may only be demoted (class = "{LIGHT}"), never promoted.\nDoor: correct the '
        f'declared cores/memory if they are wrong, or drop {CLASS_KEY}'
    )
    return [refused]


def derive(resources: Mapping[str, Any]) -> tuple[str, str]:
    """*resources*' class and why (``'4 cores'``, ``'declared light'``); unknown figures count strong.

    Raises:
        PromotionRefused: :func:`class_defects` -- the override names a class above the derived one.

    """
    if found := class_defects(resources):
        raise PromotionRefused(found[0])
    cores, memory = resources.get('cores'), _memory(resources)
    shown = ', '.join(
        part for part in (
            f'{cores} cores' if isinstance(cores, int) else '',
            f'{resources["memory"]}' if memory is not None else '',
        ) if part
    ) or 'no declared cores or memory'  # fmt: skip
    if isinstance(cores, int) and cores < LIGHT_BELOW_CORES:
        return LIGHT, shown
    if memory is not None and memory < parse('threshold', LIGHT_BELOW_MEMORY, 'size'):
        return LIGHT, shown
    if resources.get(CLASS_KEY) == LIGHT:
        return LIGHT, f'{shown}; declared light'
    return STRONG, shown


def runs_heavy_resources(resources: Mapping[str, Any]) -> bool:
    """Whether a host declaring *resources* runs heavy compute (D249): strong from a declared figure, never unknown."""
    if class_defects(resources):
        return False
    cls, why = derive(resources)
    return cls == STRONG and why[:1].isdigit()


def capability_rows(dev: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The ``[capabilities]`` rows a host's effective ``[dev]`` renders: its vendor seats, and heavy compute (D249)."""
    rows = seat_rows(dev.get('vendors', {}))
    return rows | ({CAPABILITY: {}} if runs_heavy_resources(dev.get('resources', {})) else {})


def heavy_capability_defects(host: Mapping[str, Any]) -> list[str]:
    """A host file's own ``[capabilities.heavy_compute]``, refused: the render derives it from the class (D249)."""
    caps: object = host.get('capabilities')
    if not isinstance(caps, Mapping) or CAPABILITY not in caps:
        return []
    refused = (
        f'[capabilities.{CAPABILITY}] is derived from the host class (D249: a strong host runs heavy compute, a light '
        'one never).\nDoor: drop the table; declare [dev.resources] cores and memory and the render writes it'
    )
    return [refused]


def hosts_clone() -> Path | None:
    """The hosts-config clone this machine file was rendered from (``[devhost] source``), else ``None``."""
    own: object = machineconfig.machine().get(OWN_TABLE)
    source = cast('dict[str, object]', own).get('source') if isinstance(own, dict) else None
    return Path(source) if isinstance(source, str) and source else None


def host_of(seat: str) -> str:
    """The host a task seat runs on: ``lighthost-1`` -> ``lighthost``; a seat without a numeric suffix is its host."""
    head, sep, tail = seat.strip().rpartition('-')
    return head if sep and tail.isdigit() else seat.strip()


def _declaration(host: str) -> tuple[dict[str, Any] | None, str]:
    clone = hosts_clone()
    if clone is None:
        return None, 'no hosts-config clone'
    if not (clone / 'hosts' / f'{host}.toml').is_file():
        return None, 'no host file'
    try:
        parsed, _ = devprofile.host_declaration(clone, host)
    except (OSError, tomllib.TOMLDecodeError, LookupError, TypeError) as bad:
        return None, f'{_UNREADABLE}: {bad}'
    return parsed, ''


def class_of(host: str) -> tuple[str, str]:
    """*host*'s class and why; strong when it declares nothing, light when its file cannot be read.

    Raises:
        PromotionRefused: its host file promotes it (:func:`derive`).
        ValueError: its profile line does not merge (:func:`dev_lab.dev.devprofile.profile_defects`).

    """
    parsed, why = _declaration(host)
    if parsed is None:
        return LIGHT if why.startswith(_UNREADABLE) else STRONG, why
    return derive(parsed.get('dev', {}).get('resources', {}))


def host_class(host: str) -> str:
    """``'light'`` or ``'strong'`` for *host* (:func:`class_of`)."""
    return class_of(host)[0]


def is_light(seat: str) -> bool:
    """Whether *seat*'s host is light (:func:`host_class`)."""
    return host_class(host_of(seat)) == LIGHT


def describe(seat: str) -> str:
    """``light (4 cores, 32 GiB)``, ``strong (24 cores)`` or ``strong (<why unknown>)`` for *seat*."""
    cls, why = class_of(host_of(seat))
    return f'{cls} ({why})'


def heavy(modules: Iterable[str]) -> list[str]:
    """The native-heavy ones of *modules*: a Rust build (under ``rust/``) or a vendor run (a vendor component)."""
    found: list[str] = []
    for module in modules:
        parts = [p for p in module.replace('\\', '/').split('/') if p]
        if parts and (parts[0] == 'rust' or _VENDOR & {p.lower() for p in parts}):
            found.append(module)
    return found


def strong_hosts() -> list[str]:
    """Every host whose declared figures derive strong, by name; an unknown one is not listed."""
    clone = hosts_clone()
    if clone is None or not (clone / 'hosts').is_dir():
        return []
    found: list[str] = []
    for path in sorted((clone / 'hosts').glob('*.toml')):
        try:
            cls, why = class_of(path.stem)
        except ValueError:
            continue
        if cls == STRONG and why[:1].isdigit():  # a declared figure, never an unknown host
            found.append(path.stem)
    return found


def runs_heavy(host: str) -> bool:
    """Whether *host* runs heavy compute (D249): its declaration derives strong from a declared figure."""
    cls, why = class_of(host)
    return cls == STRONG and why[:1].isdigit()


def light_here(machine: str | None = None) -> str:
    """The refusal of heavy work on this machine (or *machine*) when its host is light, else ``''``."""
    if machine is None:
        from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only for this check

        machine = machine_name()
    cls, why = class_of(machine)
    if cls != LIGHT:
        return ''
    strong = ', '.join(strong_hosts()) or '(no strong host declared in hosts-config)'
    return (
        f'light host: {machine} ({why}) is light ({_RULING}), so its heavy work is held back; light work only.\n'
        f"Door: native evidence comes from the forge's tests/rust part; push and read it (or move the work to a "
        f'strong host: {strong})'
    )


def declares_build_profile(host: str) -> bool:
    """Whether *host*'s declaration (profile under host file) holds ``[dev] native_build_env``."""
    parsed, _ = _declaration(host)
    return bool(parsed and parsed.get('dev', {}).get(NATIVE_BUILD_ENV))


def native_build_held(machine: str | None = None) -> str:
    """The refusal of a native BUILD on this machine (or *machine*), else ``''``.

    A light host builds native when its declaration holds its low-memory build profile (``[dev] native_build_env``,
    in its host file or its profile, D243): a light build, never a heavy one. Without it the refusal names that door.
    """
    if machine is None:
        from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only for this check

        machine = machine_name()
    if not (light := light_here(machine)) or declares_build_profile(machine):
        return ''
    return (
        f'{light}\nOr declare its low-memory build profile in hosts-config (its profile or hosts/{machine}.toml): '
        f'[dev] {NATIVE_BUILD_ENV} = {{ CARGO_PROFILE_RELEASE_LTO = "thin", CARGO_BUILD_JOBS = "1", ... }}, render it '
        'and bootstrap again'
    )


def refuse_light_heavy(seat: str, modules: Sequence[str], seats: Iterable[str]) -> None:
    """Refuse giving the light-host *seat* any native-heavy module of *modules*; the door lists strong *seats*."""
    if not seat or not (loaded := heavy(modules)) or not is_light(seat):
        return
    msg = (
        f'seat {seat} runs on a light host ({describe(seat)}; {_RULING}) and refuses native-heavy work: '
        f'{", ".join(loaded)} (a Rust build or a vendor run).\n'
        f'Door: reassign to a strong host -- task request seat <slug> <strong seat>, or open the task with --seat '
        f'<strong seat>; strong seats: {strong_seats(seats)}'
    )
    raise TaskRefused(msg)


def heavy_work(text: str) -> bool:
    """Whether a task goal or backlog item title *text* names native-heavy work (:data:`HEAVY_WORK`)."""
    return bool(HEAVY_WORK.search(text))


def strong_seats(seats: Iterable[str]) -> str:
    """The strong ones of *seats*, each with its class, comma-joined; a placeholder when none is."""
    strong = sorted({s for s in seats if s and not is_light(s)})
    return ', '.join(f'{s} [{describe(s)}]' for s in strong) or '(no strong seat in the ledger)'


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

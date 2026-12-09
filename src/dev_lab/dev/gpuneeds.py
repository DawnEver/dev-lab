"""GPU-QUALIFIED NEEDS: a test needing torch runs where the box's probed GPU qualifies, never by declaration.

User ruling 2026-12-06 (replacing D107's declared ``[capabilities.learn]`` / ``[capabilities.symbolic]``): the resource
markers :data:`NEEDS` are PRESENT on a host exactly when its live capacity probe (:meth:`lab_commons.box.Capacity.read`,
the ``vram_gb`` seat: the largest GPU's memory in whole GiB, floored from ``nvidia-smi``'s MiB) reads at least
:data:`MIN_VRAM_GB`. The threshold is named here once; every reader asks :func:`shortfall`:

* the forge serve's card (:func:`presences`, what the queue's :func:`dev_lab.dev.forgeprovides.unserved` reads),
* a round's supply (:func:`dev_lab.dev.forgerounds.supply_now`), the local part's host (``localpart.present_here``),
* a test's judgment on this host (:class:`dev_lab.dev.needs.Host`): a host that fails it names its reading and door.

THE THRESHOLD (user ruling 2026-12-06: 10 GB, judged by rated memory): an RTX 5080 Laptop (16 GB), an RTX PRO 4000
Blackwell (24 GB) and an RTX A2000 12GB (reads 12282 MiB, ``vram_gb`` 11) qualify; a Quadro P400 (2 GB) does not.
A capability row naming one of :data:`NEEDS` is refused (:func:`declared_defects`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Final

from lab_commons.box import Capacity
from lab_commons.box.devices import VRAM_GB
from lab_commons.compute.presence import Evidence, Presence

__all__ = [
    'MIN_VRAM_GB',
    'NEEDS',
    'RETIRED',
    'declared_defects',
    'presences',
    'present',
    'refuse_declared',
    'shortfall',
]

#: The resource markers a GPU-qualified host provides: tests importing torch (``learn``). sympy needs no GPU and no
#: marker (user ruling 2026-12-06): it is an ordinary dependency, present wherever the env is.
NEEDS: Final = frozenset({'learn'})
#: The capability rows D107 declared by hand, both retired (user ruling 2026-12-06).
RETIRED: Final = frozenset({'learn', 'symbolic'})
#: The least ``vram_gb`` (whole GiB of the largest GPU, as the box probe floors it) a qualifying host reads.
MIN_VRAM_GB: Final = 10
#: Where a host that fails goes instead.
DOOR: Final = (
    f'push: the forge routes it to a host whose GPU reads vram_gb >= {MIN_VRAM_GB} (dev_lab.dev.gpuneeds.MIN_VRAM_GB)'
)


def shortfall(capacity: Capacity) -> str | None:
    """``None`` when *capacity*'s probed GPU qualifies, else the reading that fails -- named, with its door."""
    vram = int(capacity.seats.get(VRAM_GB, 0))
    if vram >= MIN_VRAM_GB:
        return None
    blind = capacity.blind.get(VRAM_GB) or capacity.blind.get('gpu')
    reading = f'GPU probe blind ({blind})' if blind and not vram else f'vram_gb {vram} read by the box probe'
    return f'{reading}, below the {MIN_VRAM_GB} GiB a learn host needs -- {DOOR}'


def present(capacity: Capacity) -> frozenset[str]:
    """:data:`NEEDS` when *capacity* qualifies, else nothing."""
    return NEEDS if shortfall(capacity) is None else frozenset()


def presences(read: Callable[[], Capacity] = Capacity.read) -> dict[str, Presence]:
    """Each of :data:`NEEDS` as a card row: present or not, the evidence the probe's reading and the threshold."""
    capacity = read()
    why = shortfall(capacity)
    said = why or f'vram_gb {int(capacity.seats.get(VRAM_GB, 0))} >= {MIN_VRAM_GB}'
    now = datetime.now(UTC).isoformat()
    return {
        need: Presence(need, present=why is None, evidence=(Evidence('box probe: vram_gb', said, now),))
        for need in sorted(NEEDS)
    }


def declared_defects(capabilities: Mapping[str, object]) -> list[str]:
    """Each ``[capabilities.<name>]`` row naming one of :data:`RETIRED`: a GPU reading or nothing decides it."""
    return [
        f'[capabilities.{name}] is retired (user ruling 2026-12-06): '
        + (
            f'{name} is present where the probed GPU reads vram_gb >= {MIN_VRAM_GB} (dev_lab.dev.gpuneeds)'
            if name in NEEDS
            else f'{name} needs no host: its dependency is in every env'
        )
        + ' -- delete the row'
        for name in sorted(RETIRED & set(capabilities))
    ]


def refuse_declared(capabilities: Mapping[str, object]) -> None:
    """Raise :func:`declared_defects` of *capabilities* as one ValueError; nothing when there are none."""
    if found := declared_defects(capabilities):
        raise ValueError('; '.join(found))


# ORIGINAL: 2026-12-06, learn hosts chosen by GPU memory, not a declared capability.
__provenance__ = ('original',)

"""The memory one platform's pyright run takes, and its CLAIM on the box ledger (:mod:`dev_lab.dev.typecheck`).

Three runs of 3.8 GB each stood on no ledger (2026-12-27): the box read their memory as an outsider's, so a native
build was refused for want of room with no holder named, and two verifies each counted the same free memory. Each run
now holds what it takes, and queues behind other heavy work like every run on the box.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final

from lab_commons.box import Refused, hold
from lab_commons.log import emit
from lab_commons.proc import system_memory

from dev_lab.dev.heavybox import GB, UNENFORCED_PLATFORMS, WAIT_S, never_fits, reserve_mem_gb

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

__all__ = ['MEMORY_GB', 'free_memory', 'platform_workers', 'room']

#: Memory one pyright run is given (MEASURED: three on 7 GB each passed 1200 s; three on 16 GB ~3 min; 3.7 to 3.8 GB
#: each on the largest consumer).
MEMORY_GB: Final = 4


def free_memory() -> int | None:
    """What this host has free now past the margin its box keeps, in bytes; ``None`` when it cannot be read."""
    memory = system_memory()
    return None if memory is None else max(0, memory.available_bytes - int(reserve_mem_gb() * GB))


def platform_workers(memory: int | None, platforms: int) -> int:
    """How many of *platforms* pyright runs fit in the free *memory* at once, at least 1 (unknown: 1).

    MEASURED 2026-12-25: decided by the host's total, three runs of 3.4 GB each left 0.6 GB on a 32 GB box in use, and
    every session on it crawled.
    """
    return 1 if memory is None else max(1, min(platforms, memory // (MEMORY_GB * GB)))


@contextmanager
def room(root: Path, key: str, wall_s: int) -> Iterator[None]:
    """Hold one pyright run's core and memory on the box while the body runs, waiting at most ``WAIT_S`` for room.

    A run inside a claim is held by that claim. A platform without an enforcer, and a box smaller than one run, run
    unclaimed, as they did: the types are still judged there.

    Raises:
        Refused: no room came within the wait, naming what is lacking and who holds it.

    """
    if sys.platform in UNENFORCED_PLATFORMS:
        yield
        return
    what = f'pyright:{root.name}:{key}'
    claim = hold({'cpu': 1, 'mem_gb': MEMORY_GB}, wall_s, what, WAIT_S, key=f'pyright:{root}:{key}')
    try:
        claim.__enter__()
    except Refused as refused:
        if not never_fits(str(refused)):
            raise
        emit(f'{what}: runs unclaimed, this box is smaller than one run ({refused})', err=True)
        yield
        return
    try:
        yield
    finally:
        claim.__exit__(None, None, None)

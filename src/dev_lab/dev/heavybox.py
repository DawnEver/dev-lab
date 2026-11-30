"""HEAVY NATIVE WORK TAKES THE BOX: a cargo build or test runs at a DECLARED cost the one box ledger admits.

Part E of the multi-session design (user, 2026-11-29): several sessions on one workstation never run heavy work at
once. Pytest already queues through the box (:mod:`dev_lab.dev.verifybox`); a cargo ``clippy``/``doc``/``test``
compiles the workspace on every core it finds, so it takes the SAME claim -- :func:`lab_commons.box.command` at
:data:`CARGO_COST` within :data:`CARGO_WALL_S` -- and runs its ``-j`` at the cores it declared (declared == used).
``cargo fmt`` reads sources only and is :data:`LIGHT`: never boxed. A native build a dependency sync runs (maturin
through ``uv sync``) holds its OWN declared cost beside its environment seat (:func:`build_cost`): one cdylib links
no test binaries, so it asks :data:`BUILD_COST`, not the test link's 8 GB, and WAITS up to :data:`BUILD_WAIT_S` in
the queue rather than failing on a box that is briefly short (live 2026-11-29, v1 #1 host G: a sync's relock asked
8 GB of a box with 6.2 free and was refused after the 60 s of a targeted measure).

A run that cannot be admitted within its queue ceiling ends with the box's own refusal, which names every holder of
what it lacks (``verify:<owner> (pid N) holds 4 until ...``): :func:`refused` turns that record into the step's
truncation, so the wait says what it waited for. No second lock: one ledger, one admission rule.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from lab_commons.box import Refused, command, inside_a_claim, read_ended

from dev_lab.dev.gitdirs import run_owner
from dev_lab.dev.verifybox import MEASURE_WAIT_S, WAIT_S

__all__ = [
    'BUILD_COST',
    'BUILD_WAIT_S',
    'CARGO_COST',
    'CARGO_WALL_S',
    'LIGHT',
    'MEASURE_WAIT_S',
    'UNENFORCED_PLATFORMS',
    'WAIT_S',
    'boxed',
    'build_cost',
    'jobs',
    'refused',
]

#: The cores a cargo build declares, at most the host's: the ``-j`` it runs at.
CARGO_CPUS: Final = 4
#: The memory a cargo build declares, in GB: rustc and the linker of a workspace's test binaries.
CARGO_MEM_GB: Final = 8.0
#: The wall a cargo command declares, in seconds: killed past it.
CARGO_WALL_S: Final = 3600
#: The cargo commands that compile nothing, run unboxed.
LIGHT: Final = frozenset({'fmt'})
#: The platforms the box has no enforcer on (it refuses there): the run goes unboxed, as verify's does.
UNENFORCED_PLATFORMS: Final = frozenset({'darwin'})


def jobs() -> int:
    """The cores a cargo build declares and runs: :data:`CARGO_CPUS`, at most the host's."""
    return max(1, min(CARGO_CPUS, os.cpu_count() or 1))


#: A cargo build's declared claim on the box.
CARGO_COST: Final[dict[str, float]] = {'cpu': jobs(), 'mem_gb': CARGO_MEM_GB}


#: The memory a dependency sync's native build declares, in GB: rustc and the link of ONE release cdylib (maturin),
#: no test binaries. Declared, not yet measured: the box's record of the build (``peak_mem_bytes``) is the measure.
BUILD_MEM_GB: Final = 4.0
#: A dependency sync's native-build claim on the box: the cargo cores, the build's own memory.
BUILD_COST: Final[dict[str, float]] = {'cpu': jobs(), 'mem_gb': BUILD_MEM_GB}
#: The ceiling on a native dependency sync's wait in the box queue, in seconds: a box briefly short of memory is
#: waited out, a box held past it is refused with this bound named.
BUILD_WAIT_S: Final = 900.0


def build_cost(*, native: bool) -> dict[str, float]:
    """The cores and memory a dependency sync holds beside its seat: :data:`BUILD_COST` when it builds *native* code.

    Nothing for a pure-Python sync, and nothing inside a claim already holding this tree (never counted twice).
    """
    return dict(BUILD_COST) if native and not inside_a_claim() else {}


def boxed(
    argv: Sequence[str], cargo_command: str, *, root: Path, queue_s: float, outcome: Path
) -> tuple[list[str], Path | None]:
    """*argv* (``cargo <cargo_command> ...``) run in the box at :data:`CARGO_COST`, and the record to read back.

    A :data:`LIGHT` command, a tree the box already holds, or an unenforced platform runs *argv* as is (record
    ``None``); otherwise ``-j`` is the declared cores and the box admits it within *queue_s* seconds.
    """
    if cargo_command in LIGHT or inside_a_claim() or sys.platform in UNENFORCED_PLATFORMS:
        return list(argv), None
    at = list(argv).index(cargo_command) + 1
    run = [*argv[:at], '-j', str(jobs()), *argv[at:]]
    what = f'cargo {cargo_command}:{run_owner(root)}'
    return command(run, CARGO_COST, CARGO_WALL_S, queue_s, key=f'cargo:{root}', what=what, outcome=outcome), outcome


def refused(record: Path | None) -> tuple[str, ...]:
    """Why the box did not run or cut the command recorded at *record*, naming the holder; empty when it ran out."""
    if record is None:
        return ()
    ended = read_ended(record)
    if isinstance(ended, Refused):
        return (f'not run -- the box did not admit it: {ended}',)
    if ended is None:
        return (f'the box crashed: it left no record at {record} of how cargo ended',)
    if ended.killed:
        return (f'the box killed cargo past its declared memory or wall ({ended.reason})',)
    return ()

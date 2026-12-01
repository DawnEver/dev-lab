"""WHAT THE SLURM QUEUE SAYS IS OCCUPIED -- the queue half of retention's in-flight rule, and what an unread one keeps.

A queued or running job of this account works under ``runs/<sha>/tree`` or ``jobs/<sha>``
(``squeue --me -o %Z``), so that sha's tree is in flight whatever its age (:mod:`dev_lab.dev.retentionplan`). A
queue that cannot be read proves nothing: :func:`slurm_occupied` answers ``None``, the plan then reclaims only a
finished run's tree, and :data:`UNREAD_QUEUE` is the line it says, naming the cause and the door.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterable
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.hpc.slurm import WORKDIRS_COMMAND, parse_workdirs

__all__ = ['UNREAD_QUEUE', 'occupied_shas', 'slurm_occupied']


def occupied_shas(workdirs: Iterable[str]) -> set[str]:
    """The ``<sha>`` of every ``runs/<sha>/tree`` or ``jobs/<sha>`` a Slurm job's workdir is or lies under."""
    shas = set()
    for workdir in workdirs:
        parts = workdir.split('/')  # Slurm's paths are POSIX
        for i in range(len(parts) - 1):
            if (parts[i] == 'jobs' and parts[i + 1]) or (
                parts[i] == 'runs' and parts[i + 1] and parts[i + 2 : i + 3] == ['tree']
            ):
                shas.add(parts[i + 1])
    return shas


def slurm_occupied(run: Callable[..., Any] = _door.run) -> set[str] | None:
    """:func:`occupied_shas` of this account's queued and running jobs; ``None`` when the queue is unreadable."""
    try:
        done = run(list(WORKDIRS_COMMAND), capture_output=True, text=True, encoding='utf-8', errors='replace',
                   check=False, timeout=60)  # fmt: skip
    except OSError, subprocess.SubprocessError:
        return None
    return occupied_shas(parse_workdirs(done.stdout)) if done.returncode == 0 else None


#: Said when the queue cannot be read: what it keeps, and the door (the account's declared ``setup`` puts Slurm on
#: PATH, as every tick and deploy runs it).
UNREAD_QUEUE: Final = (
    f'the Slurm queue could not be read ({" ".join(WORKDIRS_COMMAND[:2])} failed or is not on PATH): only finished '
    "runs' trees go; unfinished trees, artifacts, envs, native builds and toolchains are kept -- run retention "
    "inside the account's declared setup ([hpc.clusters.<c>] setup), where squeue answers"
)

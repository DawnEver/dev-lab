"""WHAT THE SLURM QUEUE SAYS IS OCCUPIED -- the queue half of retention's in-flight rule, and what an unread one keeps.

A queued or running job of this account works under ``runs/<sha>`` -- its ``tree``, or a part's ``prep`` directory
``runs/<sha>/<part>/prep`` (measured 2026-12-01 on a verification account: every queued prep job worked there, none
counted, so only its young state kept its env) -- or ``jobs/<sha>`` (``squeue --me -o %Z``), so that sha is in
flight whatever its age (:mod:`dev_lab.dev.retentionplan`). A
queue that cannot be read proves nothing: :func:`slurm_occupied` answers ``None``, the plan then reclaims only a
finished run's tree, and :data:`UNREAD_QUEUE` is the line it says, naming the cause and the door.

A RUN FILE (``forge-runs/``) IS LIVE ONLY WHILE THE QUEUE PROVES IT (:func:`live_run_files`): a job it names is
queued or running, or it is younger than the bound (a claim before its submit, a prep that just ended and waits for
the next tick to plan its round -- measured 2026-12-01). Anything else is
STALE -- its jobs ended and no tick will settle it (a retired repo's, measured 2026-12-01 on a verification account:
150 h old, 32 jobs gone, holding a 926 k-file run "in flight") -- so it keeps nothing and goes itself.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.hpc.slurm import WORKDIRS_COMMAND, parse_workdirs

__all__ = ['QUEUED_IDS_COMMAND', 'UNREAD_QUEUE', 'live_run_files', 'occupied_shas', 'queued_ids', 'slurm_occupied']

#: This account's queued and running job ids (an array task prints ``<job>_<task>``).
QUEUED_IDS_COMMAND: Final = ('squeue', '--me', '-h', '-t', 'PENDING,RUNNING', '-o', '%i')


def occupied_shas(workdirs: Iterable[str]) -> set[str]:
    """The ``<sha>`` of every ``runs/<sha>`` or ``jobs/<sha>`` a Slurm job's workdir lies under."""
    shas = set()
    for workdir in workdirs:
        parts = workdir.split('/')  # Slurm's paths are POSIX
        for i in range(len(parts) - 1):
            if (parts[i] == 'jobs' and parts[i + 1]) or (parts[i] == 'runs' and parts[i + 1] and parts[i + 2 :]):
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


def queued_ids(run: Callable[..., Any] = _door.run) -> set[str] | None:
    """The job id of each queued or running job of this account; ``None`` when the queue is unreadable."""
    try:
        done = run(list(QUEUED_IDS_COMMAND), capture_output=True, text=True, encoding='utf-8', errors='replace',
                   check=False, timeout=60)  # fmt: skip
    except OSError, subprocess.SubprocessError:
        return None
    return (
        {line.split('_')[0].strip() for line in done.stdout.splitlines() if line.strip()}
        if done.returncode == 0
        else None
    )


def live_run_files(store: Path, *, queued: set[str] | None, now: datetime, bound: float) -> tuple[set[str], list[Path]]:
    """``(live shas, stale files)`` of the run files in *store* (module docstring); an unread queue keeps all live.

    A file that cannot be read is live by its sha in the name when it has one: an unprovable run is in flight.
    """
    live: set[str] = set()
    stale: list[Path] = []
    for path in sorted(store.glob('*.json')) if store.is_dir() else ():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            sha, jobs = str(raw['sha']), {str(j) for j in raw.get('job_ids') or ()}
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            continue
        young = now.timestamp() - path.stat().st_mtime < bound
        if queued is None or jobs & queued or young:
            live.add(sha)
        else:
            stale.append(path)
    return live, stale


#: Said when the queue cannot be read: what it keeps, and the door (the account's declared ``setup`` puts Slurm on
#: PATH, as every tick and deploy runs it).
UNREAD_QUEUE: Final = (
    f'the Slurm queue could not be read ({" ".join(WORKDIRS_COMMAND[:2])} failed or is not on PATH): only finished '
    "runs' trees go; unfinished trees, artifacts, envs, native builds and toolchains are kept -- run retention "
    "inside the account's declared setup ([hpc.clusters.<c>] setup), where squeue answers"
)


# ORIGINAL: 2026-12-01, the queue half of retention's in-flight rule, split from retentionplan
__provenance__ = ('original',)

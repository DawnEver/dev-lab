"""THE TICK READS ITS QUOTA FIRST (user order 2026-12-05: an account sat at 1001/1000 GB, QUOTA-FULL, and nothing ran).

A full account cannot refresh -- ``git fetch`` and ``uv`` fail "Disk quota exceeded" -- and a tick whose refresh fails
never reaches the serve whose retention pass would free it (:mod:`dev_lab.dev.quotawatch`). So before any refresh the
tick judges the account's quota against the two DECLARED lines, ``[retention] pressure`` (0.85) and ``refuse`` (0.95)
(:class:`dev_lab.dev.retentionplan.Policy`, the one source; no second threshold here):

* at ``pressure`` (:data:`~dev_lab.dev.quotawatch.NEAR`) it raises the ``storage`` alarm
  (:mod:`dev_lab.dev.forgealarm`: the structured line, the ``[alerts]`` channels, the host card), naming the line,
  the binding ceiling and the door;
* at ``refuse`` (:data:`~dev_lab.dev.quotawatch.FULL`) it ALSO runs the account's own ``retention --cluster --apply``
  itself, in the served checkout, then states the quota again.

An unread quota is said and decides nothing: the serve's own pass still runs every tick it is reached.
"""

from __future__ import annotations

import shlex
import sys
from collections.abc import Callable
from pathlib import Path

from lab_commons.hpc.layout import ROOT_VAR
from lab_commons.log import emit

from dev_lab.dev import quotawatch
from dev_lab.dev.diskusage import Usage, read_usage
from dev_lab.dev.forgealarm import STORAGE, Alarm
from dev_lab.dev.hpcaccount.steps import Step

__all__ = ['guard']

Reader = Callable[[Path], Usage | None]


def _read(home: Path) -> Usage | None:
    return read_usage(home, cluster=True)


def guard(
    step: Step,
    *,
    root: str,
    checkout: Path,
    home: Path,
    repo: str,
    who: str,
    alarm: Callable[[Alarm], object],
    read: Reader = _read,
) -> str:
    """Judge the quota before the refresh (module docstring); the judgment's name (``''`` under both lines)."""
    policy = quotawatch.declared_lines()
    usage = read(home)
    watch = quotawatch.judge(usage, policy)
    for line in quotawatch.lines(usage, policy):
        emit(f'[tick] {line}')
    if not watch.near:
        return watch.name
    alarm(Alarm(STORAGE, repo, f'{who} storage is at {watch.name} on {watch.binding}', watch.text))
    if watch.full:
        argv = [*step.tools.sh, f'{shlex.quote(sys.executable)} -m dev_lab.dev.retention --cluster --apply']
        what = f'retention --cluster --apply: {watch.name}, free space before the refresh'
        step.change(what, argv, cwd=checkout, env={ROOT_VAR: root})
        for line in quotawatch.lines(read(home), policy):
            emit(f'[tick] after retention: {line}')
    return watch.name

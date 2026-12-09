"""THE TICK READS ITS QUOTA FIRST (user order 2026-12-05: an account sat at 1001/1000 GB, QUOTA-FULL, and nothing ran).

A full account cannot refresh -- ``git fetch`` and ``uv`` fail "Disk quota exceeded" -- and a tick whose refresh fails
never reaches the serve whose retention pass would free it (:mod:`dev_lab.dev.quotawatch`). So before any refresh the
tick judges the account's quota against the two DECLARED lines, ``[retention] pressure`` (0.80) and ``refuse`` (0.90)
(:class:`dev_lab.dev.retentionplan.Policy`, the one source; no second threshold here):

* EVERY tick, first, the caller's streamed rules (:mod:`dev_lab.dev.accountsweep`, in process) with ``apply``: a
  finished run's tree past its keep window goes, and the build caches of one within it -- no approval (user ruling
  2026-12-05: "no approval -- build the mechanism, run it automatically"; measured that day: 990 GB of finished trees
  under ``~/lab/runs``, deleted by hand). A live run is never entered;
* at ``pressure`` (:data:`~dev_lab.dev.quotawatch.NEAR`) the full pass: every finished tree whatever its age, then the
  account's own ``retention --cluster --apply`` in the served checkout, then the quota is read again;
* ONLY WHEN THAT STILL LEAVES THE ACCOUNT AT ``pressure`` the ``storage`` alarm (:mod:`dev_lab.dev.forgealarm`: the
  structured line, the machine's ``[alerts]`` channels -- Telegram -- and the host card; never a forge issue). A
  quota under the line after cleanup pages nobody: cleanup is the remedy, not a reason to page.

WHY AT ``pressure``, NOT ``refuse`` (measured 2026-12-07, ezztz): lab_commons' home door refuses ``run submit`` at
its hard line (HOME-QUOTA-HARD, 0.90) while this guard cleaned hard and paged only at ``refuse`` (then 0.95): an
account between the two had every run released and neither the full pass nor an alarm. The full pass and the alarm
now start at the warning line, and the two lines are lab_commons' own (:class:`~dev_lab.dev.retentionplan.Policy`).

An unread quota is said and decides nothing beyond the every-tick sweep: the serve's own pass still runs.
"""

from __future__ import annotations

import shlex
import sys
from collections.abc import Callable
from pathlib import Path

from lab_commons.hpc.layout import ROOT_VAR
from lab_commons.log import emit

from dev_lab.dev import accountsweep, quotawatch
from dev_lab.dev.diskusage import Usage, read_usage
from dev_lab.dev.forgealarm import STORAGE, Alarm
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.steps import Step
from dev_lab.dev.hpcaccount.storage import sweep_spec

__all__ = ['guard']

Reader = Callable[[Path], Usage | None]
#: Runs the streamed rules on this account: ``(root, full)``.
Sweeper = Callable[[str, bool], object]


def _read(home: Path) -> Usage | None:
    return read_usage(home, cluster=True)


def _sweep(root: str, full: bool) -> object:  # noqa: FBT001 -- the Sweeper signature
    spec = sweep_spec(Target('', root), apply=True, full=full)
    home = Path.home()
    cron, live = accountsweep.crontab(), accountsweep.processes()
    return accountsweep.sweep(
        spec, home=home, root=Path(root), cron=cron, live=live, say=lambda line: emit(f'[tick] {line}')
    )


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
    sweep: Sweeper = _sweep,
) -> str:
    """Sweep, judge, clean harder at the pressure line, alarm only if still there; the judgment's name."""
    policy = quotawatch.declared_lines()
    sweep(root, False)  # noqa: FBT003 -- every tick: finished trees past their window, no approval
    usage = read(home)
    watch = quotawatch.judge(usage, policy)
    for line in quotawatch.lines(usage, policy):
        emit(f'[tick] {line}')
    if not watch.near:
        return watch.name
    sweep(root, True)  # noqa: FBT003 -- the full pass: every finished tree whatever its age
    argv = [*step.tools.sh, f'{shlex.quote(sys.executable)} -m dev_lab.dev.retention --cluster --apply']
    what = f'retention --cluster --apply: {watch.name}, free space before the refresh'
    step.change(what, argv, cwd=checkout, env={ROOT_VAR: root})
    usage = read(home)  # unread after cleanup is said, never paged: nothing shows it is still full
    watch = quotawatch.judge(usage, policy)
    for line in quotawatch.lines(usage, policy):
        emit(f'[tick] after retention: {line}')
    if watch.near:
        subject = f'{who} storage is still at {watch.name} on {watch.binding} after the full retention pass'
        alarm(Alarm(STORAGE, repo, subject, watch.text))
    return watch.name


# ORIGINAL: 2026-12-05, the HPC tick reads its quota before anything runs
__provenance__ = ('original',)

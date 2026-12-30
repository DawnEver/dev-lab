"""REPOSITORY MAINTENANCE: ``python -m dev_lab.dev.repomaint [--repo <checkout>] [--apply]``.

Measured 2026-12-02 (v1 #1246/#1196): a big Windows checkout nobody maintains degrades every git verb -- 289 packs
and 28k loose objects on one box, 75 packs and 5587 loose on another, ``merge-base --is-ancestor`` taking 8-10 s and
``rev-parse`` 3 s, so every hook, reclaim and census over it crawled. This door measures (:func:`measure`, one
``git count-objects -v``) and, with ``--apply``, runs ``git maintenance run`` with :data:`TASKS` (:func:`maintain`).

SAFE FOR A SHARED CHECKOUT with concurrent agents:

* ONE RUN PER COMMON DIR: every worktree shares the object store, so the reading, the stamp and the run are the
  common dir's, whichever worktree asked;
* NEVER MID-WRITE: an ``index.lock`` of the main checkout or of any worktree keeps the run off, named;
* NEVER A SILENT NO-OP: ``git maintenance run`` exits 0 having done nothing while ``objects/maintenance.lock``
  exists, so that lock keeps the run off, named with its age; one older than :data:`_RUN_S` is cleared and the run
  proceeds unless a git process at least as old works in the repository: one that started after the lock cannot hold
  it, and on a busy checkout some git always runs (2026-12-30: two stores went a week unpacked behind a dead lock); a
  run that leaves a due store's reading unchanged says FAILED;
* NO AGGRESSIVE PRUNE: ``gc`` keeps git's own ``gc.pruneExpire`` (two weeks by default), so an object a concurrent
  verb just wrote and has not yet referenced survives; nothing here passes ``--prune=now`` or ``--aggressive``.

SCHEDULED, BOUNDED: :func:`tick` runs inside the SessionStart background reclaim (:mod:`dev_lab.dev.reclaimrun`,
detached and per-repo locked) only when the reading is over a threshold (:data:`MAX_PACKS`, :data:`MAX_LOOSE`) and the
common dir's stamp is older than :data:`CADENCE_S`. The same run keeps the task ledger (:func:`ledger_tick`): no
session ever opens in that clone, so nothing maintained it, and on 2026-12-23 its 42,218 loose objects made one
``merge-base --is-ancestor`` outlast its 60 s bound, so every publish lost the race. The session-start check
(:mod:`dev_lab.dev.sessioncheck`) says :func:`wall` -- the counts over threshold and this door -- so a degraded store
is never silent.
"""

from __future__ import annotations

import argparse
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.census import Process, processes
from lab_commons.log import emit

from dev_lab.dev.backgroundrun import common_dir
from dev_lab.dev.checkout import git_out
from dev_lab.dev.indexlock import git_running, locks
from dev_lab.dev.taskledger import LedgerUnresolvedError, ledger
from dev_lab.dev.venvpath import running_interpreter

__all__ = ['CADENCE_S', 'MAX_LOOSE', 'MAX_PACKS', 'STAMP', 'TASKS', 'Reading', 'ledger_tick', 'main', 'maintain',
           'measure', 'tick', 'wall']  # fmt: skip

#: More packs than this and every object lookup walks them all: maintenance is due.
MAX_PACKS: Final = 50
#: More loose objects than this and git's own ``gc --auto`` threshold (6700) is near: maintenance is due.
MAX_LOOSE: Final = 5000
#: The scheduled run happens at most once per common dir per this many seconds.
CADENCE_S: Final = 24 * 3600.0
#: The stamp in the common dir whose mtime records the last scheduled run.
STAMP: Final = 'dev-lab-repomaint.stamp'
#: The ``git maintenance run`` tasks: gc at git's default expiry, the commit graph, loose objects, repack.
TASKS: Final = ('gc', 'commit-graph', 'loose-objects', 'incremental-repack')
#: A maintenance run on a 30k-object Windows store takes minutes, never an hour.
_RUN_S: Final = 3600


@dataclass(frozen=True)
class Reading:
    """One ``git count-objects -v`` of a repository's common dir."""

    common: Path
    packs: int
    loose: int
    prune_packable: int

    def over(self, *, max_packs: int | None = None, max_loose: int | None = None) -> str:
        """What exceeds its threshold, said; ``''`` when nothing does."""
        packs = MAX_PACKS if max_packs is None else max_packs
        loose = MAX_LOOSE if max_loose is None else max_loose
        said = [f'{self.packs} packs (over {packs})'] if self.packs > packs else []
        said += [f'{self.loose} loose objects (over {loose})'] if self.loose > loose else []
        return ', '.join(said)

    def line(self) -> str:
        """The reading on one line."""
        return f'{self.packs} packs, {self.loose} loose objects, {self.prune_packable} prune-packable'


def measure(root: Path) -> Reading | None:
    """*root*'s repository reading; ``None`` when git could not answer."""
    out = git_out(root, 'count-objects', '-v')
    if out is None:
        return None
    number: dict[str, int] = {}
    for line in out.splitlines():
        key, _, value = line.partition(':')
        if value.strip().isdigit():
            number[key.strip()] = int(value)
    return Reading(common_dir(root), number.get('packs', 0), number.get('count', 0), number.get('prune-packable', 0))


def _held(common: Path) -> tuple[Path, ...]:
    return tuple(lock for lock, _tree in locks(common) if lock.exists())


def _maintenance_lock(
    common: Path, trees: Iterable[Path], census: Callable[[], Iterable[Process]], now: float
) -> tuple[str, bool]:
    """``objects/maintenance.lock``: (what was said, whether the run may proceed)."""
    lock = common / 'objects' / 'maintenance.lock'
    try:
        mtime = lock.stat().st_mtime
    except OSError:
        return '', True
    since = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(mtime))
    held = f'kept     {common}  (objects/maintenance.lock held since {since}; nothing was run'
    if now - mtime <= _RUN_S:
        return f'{held}, the next tick retries)', False
    if running := git_running(trees, lambda: [p for p in census() if p.age_s is None or p.age_s >= now - mtime]):
        return f'{held}; past the {_RUN_S} s run bound but git pid {running.pid} has run since before it)', False
    try:
        lock.unlink()
    except OSError as exc:
        return f'{held}; STALE, removing it failed ({exc}): remove {lock.as_posix()}, then repomaint --apply)', False
    return f'cleared  {lock}  ({(now - mtime) / 3600:.0f} h old, no git process of this repo is)', True


def maintain(
    root: Path,
    *,
    max_packs: int | None = None,
    max_loose: int | None = None,
    census: Callable[[], Iterable[Process]] = processes,
    now: float | None = None,
) -> tuple[str, ...]:
    """Run :data:`TASKS` once for *root*'s common dir unless a tree is mid-write; one line per step."""
    before = measure(root)
    if before is None:
        return (f'kept     {root}  (git could not read it; nothing was run)',)
    if held := _held(before.common):
        named = ', '.join(lock.as_posix() for lock in held)
        return (f'kept     {before.common}  (a git verb holds {named}; nothing was run, the next tick retries)',)
    trees = [before.common.parent, *(tree for _lock, tree in locks(before.common))]
    said, proceed = _maintenance_lock(before.common, trees, census, time.time() if now is None else now)
    if not proceed:
        return (said,)
    cleared = (said,) if said else ()
    argv = ['git', '-C', str(root), 'maintenance', 'run', *(f'--task={task}' for task in TASKS)]
    try:
        done = _door.run(argv, capture_output=True, text=True, encoding='utf-8', check=False, timeout=_RUN_S)
    except (OSError, subprocess.TimeoutExpired) as failed:
        return (*cleared, f'before   {before.line()}', f'FAILED   git maintenance run ({failed})')
    (before.common / STAMP).touch()
    after = measure(root)
    lines = [*cleared, f'before   {before.line()}']
    code, said = int(done.returncode), str(done.stderr or '').strip()[-400:]
    if code != 0:
        lines.append(f'FAILED   git maintenance run (exit {code}: {said})')
    elif (
        after is not None
        and (after.packs, after.loose) == (before.packs, before.loose)
        and (due := before.over(max_packs=max_packs, max_loose=max_loose))
    ):
        lines.append(
            f'FAILED   git maintenance run changed nothing ({due} before and after; {said or "git said nothing"})'
        )
    return (*lines, f'after    {after.line() if after else "unreadable"}')


def tick(
    root: Path, *, max_packs: int | None = None, max_loose: int | None = None, now: float | None = None
) -> tuple[str, ...]:
    """The scheduled run: :func:`maintain` when over a threshold and the stamp is older than :data:`CADENCE_S`."""
    reading = measure(root)
    if reading is None or not reading.over(max_packs=max_packs, max_loose=max_loose):
        return ()
    try:
        age = (time.time() if now is None else now) - (reading.common / STAMP).stat().st_mtime
    except OSError:
        age = CADENCE_S + 1
    return maintain(root, max_packs=max_packs, max_loose=max_loose) if age > CADENCE_S else ()


def ledger_tick() -> tuple[str, ...]:
    """The scheduled run of this machine's task ledger; ``()`` where it has none."""
    try:
        return tick(ledger())
    except LedgerUnresolvedError:
        return ()


def wall(root: Path, *, max_packs: int | None = None, max_loose: int | None = None) -> str | None:
    """The session-start line when *root*'s store is over a threshold, naming this door; ``None`` when fit."""
    reading = measure(root)
    over = reading.over(max_packs=max_packs, max_loose=max_loose) if reading else ''
    if not reading or not over:
        return None
    return (
        f'repomaint: {reading.common.as_posix()} holds {over}; every git verb over it slows. Door: '
        f'{running_interpreter()} -m dev_lab.dev.repomaint --repo {root.as_posix()} --apply'
    )


def main(argv: list[str] | None = None) -> int:
    """Measure a repository; ``--apply`` runs its maintenance. Exit 2: unreadable; 1: the run failed or was kept."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.repomaint', description=main.__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='any worktree of the repository (default: cwd)')
    parser.add_argument('--apply', action='store_true', help=f'run git maintenance ({", ".join(TASKS)})')
    args = parser.parse_args(argv)
    reading = measure(args.repo)
    if reading is None:
        emit(f'{args.repo} is not a readable git checkout; pass --repo <checkout>')
        return 2
    if not args.apply:
        over = reading.over()
        verdict = f'over threshold: {over} -- run with --apply' if over else 'within thresholds'
        emit(f'{reading.common.as_posix()}: {reading.line()} ({verdict})')
        return 0
    lines = maintain(args.repo)
    for line in lines:
        emit(line)
    return 1 if any(line.startswith(('FAILED', 'kept')) for line in lines) else 0


if __name__ == '__main__':
    raise SystemExit(main())

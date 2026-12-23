"""THE MACHINE RECLAIMS ON A CLOCK: one bounded pass over every ``[repos]`` checkout, until the disk is comfortable.

User ruling 2026-12-07: garbage is cleaned regularly, by mechanism, never bypassed -- a workstation's checkout volume
kept falling to the ``[storage]`` floor (:func:`lab_commons.storage.free_floor`) and every local verify was refused.
The doors existed (``worktrees --prune``, ``branchset --apply``, ``venvprune --apply``) but each ran only when called,
and :mod:`dev_lab.dev.reclaimrun` only for the ONE repository a session started in.

THE TRIGGER is the machine's ``Stop`` hook (:mod:`dev_lab.dev.machinehooks`), not session start nor a machine tick:
it already runs from the machine's CURRENT dev-lab environment in every session of every family repo, however old
that checkout's kit; it fires as work happens (every turn end), so a backlog drains while sessions work, not only
when one begins; and a tick (:mod:`dev_lab.dev.forgetick`) lives on the forge serve host, not on every workstation.
Fired that often, :func:`detach` starts a pass at most once per :data:`INTERVAL_S` (a stamp beside a MACHINE lock,
so concurrent sessions start one pass), or at once when a volume is already under its floor. The hook only SPAWNS
it: the pass runs detached, never in a session's critical path.

IT NEVER BURDENS THE BOX (user ruling 2026-12-07: hundreds to thousands of worktrees and environments must not cost
CPU, memory or a blocked session). Measured 2026-12-07 on a workstation (v1: 163 worktrees, 532 environment
directories of ~30 000 files each): every git spawn cost ~1 s of wall time and almost no CPU, ``git cherry`` against
one holder 45-59 s, a clean check ~6 s, and one environment's file walk 190 s -- the cost is waiting on the disk, so:

* the pass runs at LOW PRIORITY (:func:`lower_priority`: Windows ``BELOW_NORMAL`` plus background I/O and memory
  priority; ``nice 10`` elsewhere), which its git children inherit, so a session's own work always comes first;
* each tree's KEEP verdict is REMEMBERED (:mod:`dev_lab.dev.reclaimmemo`, keyed by HEAD sha, index mtime and holder
  tips, read without a git call per tree) and only a changed tree is judged again;
* the lanes phase reads ancestry in ONE batched ``for-each-ref --merged`` (:func:`dev_lab.dev.checkout.ancestry`);
* an environment is only MOVED ASIDE (one rename) when judged; :func:`drain` deletes what was moved aside with the
  time the pass has left, so a slow deletion never holds a judgment back;
* :data:`BUDGET_S` bounds the pass and the next one RESUMES at the repository it stopped in (a cursor beside the
  stamp), so every repository is reached however large the first ones are.

ONE PASS (:func:`reclaim_pass`) walks the repositories in ``[repos]`` order through :data:`PHASES`, cheapest bytes
first, re-measuring the repository's volume after each phase:

1. ``lanes`` -- :func:`lane_envs`: every linked worktree whose HEAD is an ancestor of a holder ref (the trunk's
   authority or a session's integration, :func:`dev_lab.dev.branchset.holders`), with no tracked change nor
   untracked work, not live (:func:`dev_lab.dev.reclaim.occupancy`, :func:`dev_lab.dev.livesession.live_session`),
   loses its ``.venvs/*`` and ``.venv`` (each whole or not at all, :func:`dev_lab.dev.venvcurrent.reclaimed`) --
   unless another worktree's overlay borrows one (:func:`dev_lab.dev.venvshare.lends`); its ``.venv`` goes only
   with every environment;
2. ``envs`` -- :func:`dev_lab.dev.venvprune.sweep`: superseded and abandoned environments of the checkout's trees;
3. ``trees`` -- :func:`dev_lab.dev.branchset.apply_local`: landed, clean, unoccupied worktrees removed whole, then
   landed local branches deleted, pinned to the sha a fresh ancestry check saw;
4. ``drain`` -- :func:`drain`: the environments moved aside are deleted while the budget lasts (the rest next pass).

It stops at :data:`BUDGET_S` (the rest is the next pass's) or once every volume it touched holds
``floor + MARGIN_BYTES`` free. It never touches unlanded work, a live tree, or origin (no network verb runs).
Its last line is the CENSUS -- freed, held and why, and why it stopped -- written to
``output/logs/<yy>/<mm>/<dd>/reclaim-machine/`` of the machine's dev-lab checkout with every line before it.

``python -m dev_lab.dev.machinereclaim [--detach] [--budget S]``; always exits 0.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

from lab_commons import home
from lab_commons.compute.floor import measure
from lab_commons.log import emit
from lab_commons.storage import free_floor

from dev_lab.dev.backgroundrun import detach_argv, held
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, declared_branchset
from dev_lab.dev.branchset import holders as holder_refs
from dev_lab.dev.checkout import ancestry, worktrees
from dev_lab.dev.livesession import live_session
from dev_lab.dev.reclaim import QUIET_S, declared_generated, occupancy, unlanded_work
from dev_lab.dev.reclaimmemo import Memo, branch_tips, key
from dev_lab.dev.venvcurrent import RECLAIMING, reclaimed
from dev_lab.dev.venvpointer import HOME, POINTER, is_link
from dev_lab.dev.venvprune import sweep
from dev_lab.dev.venvshare import lends

__all__ = [
    'BUDGET_S', 'INTERVAL_S', 'MARGIN_BYTES', 'PHASES', 'Pass', 'Phase', 'detach', 'drain', 'lane_envs',
    'lower_priority', 'main', 'reclaim_pass',
]  # fmt: skip

_GIB: Final = 2**30
#: Free space above the floor at which a pass stops early: room for a few builds before the next pass.
MARGIN_BYTES: Final = 20 * _GIB
#: Seconds one pass works before leaving the rest to the next one.
BUDGET_S: Final = 600.0
#: The least time between two passes the Stop hook starts (a volume under its floor starts one regardless).
INTERVAL_S: Final = 6 * 3600.0  # every 6 h (user ruling D163)
_LOCK: Final = 'dev-lab-machine-reclaim.lock'
_STAMP: Final = 'dev-lab-machine-reclaim.stamp'
_CURSOR: Final = 'dev-lab-machine-reclaim.next'
_MEMO: Final = 'dev-lab-machine-reclaim.memo.json'
_BELOW_NORMAL: Final = 0x4000
_BACKGROUND_BEGIN: Final = 0x00100000
_NICE: Final = 10


def lower_priority() -> None:
    """Run this process (and the git it spawns) after every session's work: below-normal CPU, background I/O."""
    if sys.platform != 'win32':
        # setpriority, not os.nice: after os.nice a macOS child still read niceness 0 (promote run 48543095824).
        with contextlib.suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, 0, os.getpriority(os.PRIO_PROCESS, 0) + _NICE)
        return
    import ctypes  # noqa: PLC0415 -- Windows only

    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    me = ctypes.c_void_p(kernel.GetCurrentProcess())
    kernel.SetPriorityClass(me, _BACKGROUND_BEGIN)  # I/O and memory priority very low; not inherited
    kernel.SetPriorityClass(me, _BELOW_NORMAL)  # CPU below normal; inherited by every git child


@dataclass
class Pass:
    """One pass's state a phase reads: its deadline on :func:`time.monotonic` and its remembered verdicts."""

    deadline: float
    clock: Callable[[], float] = field(default=time.monotonic)
    memo: Memo = field(default_factory=Memo)

    def left(self) -> float:
        """Seconds the pass may still spend."""
        return max(0.0, self.deadline - self.clock())

    def spent(self) -> bool:
        """Whether the deadline has passed."""
        return self.left() <= 0.0


Phase = Callable[[Path, Pass], Sequence[str]]


def _env_dirs(tree: Path) -> list[Path]:
    homes = sorted(p for p in (tree / HOME).iterdir() if p.is_dir()) if (tree / HOME).is_dir() else []
    pointer = tree / POINTER
    return [*homes, pointer] if pointer.is_dir() and not is_link(pointer) else homes


def lane_envs(
    root: Path,
    *,
    occupied: Callable[[Path], bool] | None = None,
    quiet_s: float = QUIET_S,
    holders: Sequence[str] | None = None,
    memo: Memo | None = None,
    remove: bool = True,
) -> tuple[str, ...]:
    """Remove the environments of every MERGED, clean, idle linked worktree of *root*; one line per tree touched.

    Ancestry is read once for every tree; a tree's remembered keep verdict (*memo*) stands while its inputs are
    unchanged. Without *remove* an environment is only moved aside, for :func:`drain`.
    """
    if holders is None:
        try:
            holders = holder_refs(root, declared_branchset(root))
        except BranchSetNotDeclared as exc:
            return (f'kept     {root}  lanes (no branchset: {exc})',)
    holders = tuple(holders)
    is_occupied = occupied or occupancy()
    generated = declared_generated(root)
    tips = branch_tips(root, holders)
    held = ancestry(root, holders)
    memo = memo if memo is not None else Memo()
    out: list[str] = []
    listed = worktrees(root) or ()
    checkouts = tuple(path for path, _branch in listed)
    for tree, _branch in listed[1:]:
        envs = [env for env in _env_dirs(tree) if not env.name.endswith(RECLAIMING)]
        if not envs:
            continue
        stamp = key(tree, tips, holders)
        why = memo.recall('lanes', tree, stamp)
        if why is None:
            head = stamp.split('|', 1)[0]
            why = 'unmerged' if held is None or not head or not held.held(head) else ''
            why = why or ('uncommitted' if unlanded_work(tree, generated) else '')
            memo.remember('lanes', tree, stamp if held is not None else '', why)  # a git failure is not remembered
        if not why and (is_occupied(tree) or live_session(tree, quiet_s)):
            why = 'live'
        why = why or lends(tree, checkouts=checkouts)
        if not why:
            said = [reclaimed(env, remove=remove) for env in envs]
            out.extend(said)
            if is_link(tree / POINTER) and all(line.startswith('reclaimed') for line in said):
                (tree / POINTER).unlink(missing_ok=True)  # a kept environment keeps the pointer naming it
            continue
        out.append(f'kept     {tree}  ({why})')
    return tuple(out)


def _lanes(root: Path, state: Pass) -> Sequence[str]:
    return lane_envs(root, memo=state.memo, remove=False)


def drain(root: Path, state: Pass) -> Sequence[str]:
    """Delete the environments moved aside in *root*'s trees while *state* has time; the rest wait for a pass."""
    out: list[str] = []
    for tree in (root, *(path for path, _branch in (worktrees(root) or ())[1:])):
        for env in [*_env_dirs(tree), tree / (POINTER + RECLAIMING)]:
            if env.name.endswith(RECLAIMING) and env.is_dir():
                if state.spent():
                    return (*out, f'kept     {env}  (deferred: the pass budget is spent; the next pass deletes it)')
                out.append(reclaimed(env))
    return tuple(out)


def _envs(root: Path, budget: Pass) -> Sequence[str]:
    del budget

    trees = [root, *(path for path, _branch in (worktrees(root) or ())[1:])]
    done, kept = sweep(trees, trees=tuple(trees))
    return (*done, *(f'kept     {line}' for line in kept))


def _trees(root: Path, state: Pass) -> Sequence[str]:

    try:
        lines = apply_local(root, declared_branchset(root), budget_s=state.left(), memo=state.memo)
    except BranchSetNotDeclared as exc:
        return (f'kept     {root}  trees (no branchset: {exc})',)
    return lines if lines is not None else (f'kept     {root}  trees (git could not read its branches)',)


#: The phases of a pass, cheapest bytes first.
PHASES: Final[tuple[tuple[str, Phase], ...]] = (
    ('lanes', _lanes), ('envs', _envs), ('trees', _trees), ('drain', drain),
)  # fmt: skip


def _measure(path: Path) -> int:

    return measure(path, free_floor())[0]


def _held_kind(line: str) -> str:
    inner = line.split('(', 1)[1] if '(' in line else 'unnamed'
    return inner.split(' -- ', 1)[0].split(':', 1)[0].split(';', 1)[0].rstrip(')').strip()[:40]


@dataclass
class _Tally:
    """What a pass did: each phase's removals, each held reason's count, and each volume's free bytes."""

    phases: dict[str, int]
    held: dict[str, int] = field(default_factory=dict[str, int])
    before: dict[str, int] = field(default_factory=dict[str, int])
    after: dict[str, int] = field(default_factory=dict[str, int])

    def count(self, phase: str, line: str) -> None:
        """Count *line* of *phase*: a removal, or a held tree under its reason."""
        if line.startswith(('reclaimed', 'removed', 'deleted ')):
            self.phases[phase] += 1
        elif line.startswith('kept'):
            kind = _held_kind(line)
            self.held[kind] = self.held.get(kind, 0) + 1


def _repo(
    root: Path, tally: _Tally, *, comfortable: int, budget: Pass, free: Callable[[Path], int],
    phases: Sequence[tuple[str, Phase]], say: Callable[[str], None] | None,
) -> None:  # fmt: skip
    """Run *phases* over one repository until its volume is comfortable or the budget is spent."""
    volume = Path(root).resolve().anchor or str(root)
    now = free(root)
    tally.before.setdefault(volume, now)
    tally.after[volume] = now
    for name, phase in phases:
        if now >= comfortable or budget.spent():
            return
        for line in phase(root, budget):
            if say:
                say(line)
            tally.count(name, line)
        now = tally.after[volume] = free(root)


def reclaim_pass(
    repos: Mapping[str, Path],
    *,
    floor_bytes: int,
    margin_bytes: int = MARGIN_BYTES,
    budget_s: float = BUDGET_S,
    free: Callable[[Path], int] = _measure,
    phases: Sequence[tuple[str, Phase]] = PHASES,
    say: Callable[[str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    memo: Memo | None = None,
    start: str | None = None,
    on_stop: Callable[[str], None] | None = None,
) -> str:
    """One bounded pass over *repos* from *start*; every line goes to *say*, and the census line is returned (and said).

    A pass its budget stops tells *on_stop* the repository it stopped in: where the next pass starts.
    """
    started = clock()
    budget = Pass(started + budget_s, clock, memo if memo is not None else Memo())
    names = list(repos)
    if start in names:
        at = names.index(start)
        repos = {name: repos[name] for name in names[at:] + names[:at]}
    comfortable = floor_bytes + margin_bytes
    tally = _Tally({name: 0 for name, _phase in phases})
    missing = [name for name, root in repos.items() if not (Path(root) / '.git').exists()]
    stopped = 'done'
    for name, root in repos.items():
        if name in missing:
            continue
        _repo(Path(root), tally, comfortable=comfortable, budget=budget, free=free, phases=phases, say=say)
        if budget.spent():
            stopped = 'budget'
            if on_stop:
                on_stop(name)
            break
    if tally.after and all(v >= comfortable for v in tally.after.values()):
        stopped = 'comfortable'
    gained = sum(tally.after[v] - tally.before[v] for v in tally.after)
    lowest = min(tally.after.values(), default=0)
    counts = ', '.join(f'{name} {n}' for name, n in tally.phases.items())
    why = ', '.join(f'{kind} {n}' for kind, n in sorted(tally.held.items(), key=lambda kv: -kv[1])[:6])
    census = (
        f'reclaim: freed {gained / _GIB:.1f} GiB in {clock() - started:.0f} s ({counts or "no phase"}); '
        f'lowest free {lowest / _GIB:.1f} GiB vs floor {floor_bytes / _GIB:g} + {margin_bytes / _GIB:g} GiB; '
        f'held {sum(tally.held.values())}{f" ({why})" if why else ""}; stopped: {stopped}'
        + (f'; skipped (no checkout): {", ".join(missing)}' if missing else '')
    )
    if say:
        say(census)
    return census


def _output() -> Path:
    main = home.repos().get('dev-lab')
    return Path(main) / 'output' if main else Path.home()


def _state_dir() -> Path:
    """The lock, stamp, cursor and memo: ``output/cache/machinereclaim/``, a directory dev-lab's layout declares."""
    return _output() / 'cache' / 'machinereclaim'


def _log_root() -> Path:
    """Where the pass's dated log goes: the family ``output/logs/<yy>/<mm>/<dd>/reclaim-machine/``."""
    return _output() / 'logs'


def _under_floor(repos: Mapping[str, Path]) -> bool:

    floor = free_floor().bytes
    return any(_measure(root) < floor for root in repos.values() if Path(root).is_dir())


def detach(*, now: float | None = None, state: Path | None = None) -> str:
    """Start a background pass unless one ran within :data:`INTERVAL_S` (and no volume is under its floor); why."""
    where = state or _state_dir()
    stamp = where / _STAMP
    moment = time.time() if now is None else now
    try:
        recent = moment - stamp.stat().st_mtime < INTERVAL_S
    except OSError:
        recent = False
    if recent and not _under_floor(home.repos()):
        return 'reclaim: a pass ran within the interval; none started'
    where.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    detach_argv(where, ['-m', 'dev_lab.dev.machinereclaim'])
    return ''


def _run(budget_s: float) -> str | None:

    where = _state_dir()
    where.mkdir(parents=True, exist_ok=True)
    with held(where, at=where / _LOCK) as mine:
        if not mine:
            return None
        lower_priority()
        memo = Memo.load(where / _MEMO)
        cursor = where / _CURSOR
        try:
            start = cursor.read_text(encoding='utf-8').strip() or None
        except OSError:
            start = None
        cursor.unlink(missing_ok=True)
        stamp = datetime.now().astimezone()
        log = _log_root() / stamp.strftime('%y/%m/%d') / 'reclaim-machine' / f'{stamp:%H%M%S}-{os.getpid()}.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('w', encoding='utf-8') as sink:

            def say(line: str) -> None:
                sink.write(line + '\n')
                sink.flush()

            def stopped_in(name: str) -> None:
                cursor.write_text(name, encoding='utf-8')

            try:
                return reclaim_pass(
                    home.repos(), floor_bytes=free_floor().bytes, budget_s=budget_s, say=say, memo=memo, start=start,
                    on_stop=stopped_in,
                )  # fmt: skip
            finally:
                memo.save()


def main(argv: Sequence[str] | None = None) -> int:
    """Run one machine reclaim pass here, or ``--detach`` it (at most once per interval); always 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.machinereclaim', description=main.__doc__)
    parser.add_argument('--detach', action='store_true', help='start a background pass, at most once per interval')
    parser.add_argument('--budget', type=float, default=BUDGET_S, help=f'seconds a pass works (default {BUDGET_S:g})')
    args = parser.parse_args(argv)
    try:
        if args.detach:
            if said := detach():
                emit(said)
            return 0
        census = _run(args.budget)
    except OSError as exc:  # a hook's pass never fails the session it serves
        emit(f'reclaim did not run: {exc}; door: python -m dev_lab.dev.machinereclaim')
        return 0
    emit(census or 'reclaim: another pass holds the machine lock; nothing done')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

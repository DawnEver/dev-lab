"""THE SESSION-END LEFTOVER REPORT: a lane this session touched that holds uncommitted or unpushed work, at Stop.

Run by :mod:`dev_lab.dev.machinehooks` at every main-session stop, from the machine's dev-lab environment.

A LANE IS ATTRIBUTED BY ITS CREATOR MARK, never by when it moved. A session's lanes are its own tree plus every
worktree whose admin directory carries its id (:data:`dev_lab.dev.sessionworktrees.SESSION_MARK`, written when the
session added it). The checkout is SHARED (``SHARED-CHECKOUT``): a lane another session marked, or no session marked,
whose git state (``index``, ``HEAD`` log) moved since this session began is still reported, under its owner and
marked ``not yours``, with its door prefixed ``lane owner only`` -- no cleanup keys on it. Attributing by the moved
stamps alone listed five lanes of a concurrent session on another task as this session's (2026-12-15).

A LAND HOLDS THE PUSH (#2030): a task integration branch whose unpushed commits wait for its PR's LAND at origin's
head says so through the land-wait row's own reader (:func:`dev_lab.dev.landwait.waiting`) and demands no push.

Each line names the lane, what it holds and its door (MERGE-OR-DELETE). A feature lane ``pr/<task>/<feature>``
with commits no origin ref holds is judged against its task branch and the trunk, from local refs only: when every
non-merge commit it holds is already in ``origin/pr/<task>/integration`` or the origin trunk, what is left is sync
merges of a CLOSED or FOLDED lane, and the door is :data:`DELETE_DOOR` -- a push would meet
NO-PUSH-ONTO-A-CLOSED-PR and a commit the frozen rows. Otherwise the PR's state is not read (no network inside the
budget), so the line says so and names both doors: push while its PR is open, else :data:`FOLD_DOOR`.

THE CENSUS HAS A BUDGET (#1542): a box of hundreds of lanes outran the Stop hook's limit, deferring the census every
time. It reads local refs only -- "unpushed" and "never been pushed" are judged against the local remote-tracking refs,
never a fetch or ``ls-remote`` -- checks the session's own lane first, and stops at :data:`LANE_BUDGET_S`, saying how
many lanes went unchecked and :data:`ALL_DOOR`, which runs the census over every lane with no budget.

THE BUDGET IS A DEADLINE, NOT A CHECKPOINT (measured 2026-12-06 on a box of 152 lanes): one lane costs ~2-4 s
(``git status`` plus ``rev-list --not --remotes=origin`` over ~900 remote refs), and a budget read only between lanes
overran to 34 s. So the touched lanes are checked :data:`LANE_WORKERS` at a time, every git call's timeout is what
is left of the budget, and a pushed lane whose origin branch already holds ``HEAD`` skips the all-remotes walk (an
empty difference against one origin ref is empty against all of them). The forge read runs beside the census.

THE OPEN-PR REMINDER (the seat goal, 2026-12-03): a seat -- ``$HARNESS_MACHINE``, the first field of the provenance
stamp opening every PR body it creates (:mod:`dev_lab.dev.forgestamp`) -- holding more than :data:`OPEN_PR_CAP`
open PRs across the declared ``[repos]`` hears ONE ``WARN`` line naming the count and the cap. A reminder only
(D474): it never refuses and never changes the hook's exit. The forge read is bounded by :data:`CENSUS_BOUND_S`; an
answer that does not come in time, or a failure, says nothing.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from datetime import datetime
from pathlib import Path
from typing import Final

from lab_commons.config import section
from lab_commons.log import emit

from dev_lab.dev import harness, taskhead
from dev_lab.dev.checkout import git_answer, worktrees
from dev_lab.dev.forgestamp import seat_of
from dev_lab.dev.gitdirs import common_dir, git_dir
from dev_lab.dev.sessionworktrees import me, owner
from dev_lab.dev.taskremind import PUSH_DOOR

__all__ = [
    'ALL_DOOR', 'CENSUS_BOUND_S', 'DELETE_DOOR', 'DOOR', 'EITHER_DOOR', 'FOLD_DOOR', 'LANE_BUDGET_S', 'LANE_WORKERS',
    'OPEN_PR_CAP', 'cap_lines', 'leftovers', 'lines', 'main', 'own_open_prs', 'seat_open_prs',
]  # fmt: skip

#: The most open PRs a seat holds before Stop reminds it (seat goal step 5). D474: a reminder only, never a refusal;
#: the number is pending the user's confirmation.
OPEN_PR_CAP: Final = 5
#: The bound of the Stop census's forge read, in seconds: past it the census says nothing.
CENSUS_BOUND_S: Final = 10.0

#: The flag every census git call leads with: git takes no optional lock (``index.lock`` on a status refresh).
_READ_ONLY: Final = ('--no-optional-locks',)
#: The leftover census deadline at Stop, in seconds: a 152-lane box measured its whole Stop at 14 s (2026-12-06).
LANE_BUDGET_S: Final = 12.0
#: How many lanes the census checks at once: each check is a few git processes, mostly waiting on the disk.
LANE_WORKERS: Final = 8
#: What lists every lane's leftovers when the budget cut the census short.
ALL_DOOR: Final = 'python -m dev_lab.dev.sessionlanes (every lane of this repository, no budget)'

#: What clears a leftover: commit the edits on the lane's branch, then push it.
DOOR: Final = 'commit it, then ' + PUSH_DOOR
#: A lane whose work its task branch or the trunk already holds: delete it, never push it (MERGE-OR-DELETE).
DELETE_DOOR: Final = (
    '{task_branch} or the trunk already holds its work (what is left is sync merges; a push onto a closed PR is '
    'refused): python -m dev_lab.dev.branchset --apply, or python -m dev_lab.dev.worktrees --remove {name}'
)
#: A lane whose PR was closed or folded with work not yet landed: merge it into its task branch (D558).
FOLD_DOOR: Final = (
    'from where {task_branch} is checked out, git merge {branch}, then '
    'python -m dev_lab.dev.netverb -- git push origin {task_branch}'
)
#: A feature lane with unlanded work whose PR state the census cannot read: both doors.
EITHER_DOOR: Final = 'PR state unknown at Stop -- if its PR is open: {push}; if CLOSED or FOLDED: {fold}'

#: What a lane with commits ahead of its own origin branch holds.
_UNPUSHED: Final = 'unpushed commit(s)'
#: The per-tree git files whose time says the tree was worked in.
_STAMPS: Final = ('index', 'logs/HEAD', 'HEAD')


class _Spent(Exception):
    """The census deadline passed inside a lane's check: the lane counts as unchecked."""


def _git(tree: Path, *args: str, until: float | None = None, clock: Callable[[], float] = time.monotonic) -> str | None:
    """``git <args>`` in *tree*, or ``None`` when git could not answer; raises :class:`_Spent` past *until*.

    READ-ONLY GIT: every call carries ``--no-optional-locks``. A plain ``git status`` refreshes the index and so takes
    ``index.lock``; a census killed at its budget mid-write left a stale ``index.lock`` in a lane, which then refused
    that lane's next commit (2026-12-07). The census only reads, so it never takes the lock.
    """
    args = (*_READ_ONLY, *args)
    if until is None:
        return git_answer(tree, *args)[0]
    left = until - clock()
    if left <= 0:
        raise _Spent
    out = git_answer(tree, *args, timeout=left)[0]
    if out is None and clock() >= until:
        raise _Spent
    return out


def _main(tree: Path) -> Path | None:
    """The main checkout of *tree*'s repository (read from git's files, no subprocess); ``None`` outside one."""
    common = common_dir(tree)
    return common.parent if common is not None else None


def _trees(main: Path) -> list[tuple[Path, str]]:
    """``(tree, branch or '')`` of every worktree of *main*'s repository, the main checkout included."""
    return [(tree, '' if branch == 'detached' else branch) for tree, branch in worktrees(main) or ()]


def _touched(tree: Path, since: float) -> bool:
    if not (tree / '.git').exists():  # a missing listed worktree must not inherit its parent's stamps
        return False
    own_dir = git_dir(tree)
    if own_dir is None:
        return False
    stamps = (own_dir / name for name in _STAMPS)
    return any(stamp.is_file() and stamp.stat().st_mtime >= since for stamp in stamps)


def _count(tree: Path, *args: str, until: float | None, clock: Callable[[], float]) -> int:
    out = _git(tree, 'rev-list', '--count', 'HEAD', '--not', *args, until=until, clock=clock)
    return int(out.strip()) if out else 0


def _left(
    tree: Path, branch: str, until: float | None = None, clock: Callable[[], float] = time.monotonic
) -> list[str]:
    """What *tree* (on *branch*) holds that is not on origin; raises :class:`_Spent` past *until* by *clock*."""
    status = _git(tree, 'status', '--porcelain', '--untracked-files=no', until=until, clock=clock)
    found = ['uncommitted changes'] if status else []
    if branch:
        # Work is unpushed only when no origin branch holds it: a lane that landed and whose branch was deleted
        # (or a fresh lane still at integration) holds nothing to push -- measured on a consumer, a merged lane
        # read "never been pushed". Its own origin branch is asked first: nothing ahead of it is nothing ahead of
        # every origin ref, and that one-ref walk is a fraction of the all-remotes one.
        own = f'refs/remotes/origin/{branch}'
        pushed = _git(tree, 'rev-parse', '--verify', '--quiet', own, until=until, clock=clock) is not None
        held = pushed and not _count(tree, own, until=until, clock=clock)
        ahead = 0 if held else _count(tree, '--remotes=origin', until=until, clock=clock)
        if ahead:
            found.append(f'{ahead} {_UNPUSHED}' if pushed else 'never been pushed')
    return found


def _task_branch(branch: str) -> str:
    """``pr/<task>/integration`` for a feature lane ``pr/<task>/<feature>``; ``''`` for any other branch."""
    prefix, task, feature = [*branch.split('/', 2), '', ''][:3]
    lane = prefix == 'pr' and task and feature and taskhead.task_of(branch) is None
    return taskhead.default_head(task) if lane else ''


def _trunk(tree: Path) -> str:
    with contextlib.suppress(Exception):  # an unreadable declaration: judge against the task branch alone
        from dev_lab.dev.lanepolicy import load_policy  # noqa: PLC0415 -- read only for an unpushed feature lane

        return load_policy(tree).integration
    return ''


def _door(
    tree: Path, branch: str, left: list[str], until: float | None = None, clock: Callable[[], float] = time.monotonic
) -> str:
    """The door of *tree*'s *left*: MERGE-OR-DELETE's for a feature lane with commits no origin ref holds."""
    if not branch:
        return 'commit it on a branch (the tree is detached), then push'
    push = DOOR.format(branch=branch)
    task_branch = _task_branch(branch)
    if not task_branch or not any('push' in what for what in left):
        return push
    held = [
        f'refs/remotes/origin/{name}'
        for name in (task_branch, _trunk(tree))
        if name
        and _git(tree, 'rev-parse', '--verify', '--quiet', f'refs/remotes/origin/{name}', until=until, clock=clock)
    ]
    own = _git(tree, 'rev-list', '--count', '--no-merges', 'HEAD', '--not', *held, until=until, clock=clock)
    if held and own is not None and not int(own.strip() or 0):
        return DELETE_DOOR.format(task_branch=task_branch, name=tree.name)
    fold = FOLD_DOOR.format(task_branch=task_branch, branch=branch)
    return EITHER_DOOR.format(push=push, fold=fold)


def _check(
    tree: Path, branch: str, until: float | None = None, clock: Callable[[], float] = time.monotonic
) -> tuple[list[str], str]:
    """``(what *tree* holds, its door)``; raises :class:`_Spent` past *until*."""
    left = _left(tree, branch, until, clock)
    ahead = next((what.split()[0] for what in left if what.endswith(_UNPUSHED)), '')
    if ahead and (wait := _land_wait(tree, branch, ahead, until, clock)):
        return [wait if what.endswith(_UNPUSHED) else what for what in left], ''
    return left, (_door(tree, branch, left, until, clock) if left else '')


def _land_wait(tree: Path, branch: str, ahead: str, until: float | None, clock: Callable[[], float]) -> str | None:
    """The land-wait row's word on *branch*'s *ahead* commits when a LAND holds them; asked only of a task branch."""
    if taskhead.task_of(branch) is None:
        return None
    from dev_lab.dev.landwait import STOP_DEADLINE_S, waiting  # noqa: PLC0415 -- the forge only for a held branch

    bound = STOP_DEADLINE_S if until is None else min(STOP_DEADLINE_S, until - clock())
    return waiting(tree, branch, ahead, deadline_s=bound) if bound > 0 else None


def leftovers(
    tree: Path,
    *,
    since: float,
    own: Path | None = None,
    session: str = '',
    budget_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """One line per lane of *tree*'s repository that holds leftover state: *own*, *session*'s, or moved since *since*.

    A lane is *session*'s when it is *own* or carries *session*'s creator mark; any other lane listed is marked
    ``not yours`` under its owner (the mark's session, or none).

    Local refs only. With *budget_s*, the census stops once it is spent -- a deadline every git call is bounded by --
    and closes with one line naming how many lanes went unchecked and :data:`ALL_DOOR`; *own* is checked first, so
    the budget never skips it. Touched lanes are checked :data:`LANE_WORKERS` at a time; lines keep lane order.
    """
    main = _main(tree)
    if main is None:
        return []
    own_at = own.resolve() if own is not None else None
    lanes = sorted(_trees(main), key=lambda one: one[0].resolve() != own_at)
    deadline = None if budget_s is None else clock() + budget_s
    pool = ThreadPoolExecutor(max_workers=LANE_WORKERS, thread_name_prefix='lane')
    checks: dict[int, Future[tuple[list[str], str]]] = {}
    for at, (lane, branch) in enumerate(lanes):
        if lane.resolve() == main.resolve() and not branch:
            continue  # a detached main checkout is the session start's MAIN-CHECKOUT-ON-INTEGRATION, not a lane
        if _yours(lane, own_at, session) or _touched(lane, since):
            checks[at] = pool.submit(_check, lane, branch, deadline, clock)
    said: list[str] = []
    try:
        said = _said(lanes, checks, own_at=own_at, session=session, budget_s=budget_s, deadline=deadline, clock=clock)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # a running check ends by its own git timeout
    return said


def _outcome(
    check: Future[tuple[list[str], str]], deadline: float | None, clock: Callable[[], float]
) -> tuple[list[str], str] | None:
    """*check*'s ``(lines, door)``, or ``None`` when the census deadline passed before it answered."""
    if deadline is None:
        return check.result()
    left_s = deadline - clock()
    if left_s <= 0:
        return None
    try:
        return check.result(timeout=left_s)
    except Late, _Spent:
        return None


def _said(
    lanes: list[tuple[Path, str]],
    checks: dict[int, Future[tuple[list[str], str]]],
    *,
    own_at: Path | None,
    session: str,
    budget_s: float | None,
    deadline: float | None,
    clock: Callable[[], float],
) -> list[str]:
    said: list[str] = []
    for done, (lane, branch) in enumerate(lanes):
        check = checks.get(done)
        if check is None:
            continue
        outcome = _outcome(check, deadline, clock)
        if outcome is None:
            said.append(
                f'LEFTOVER census stopped at its {budget_s:g} s budget: {len(lanes) - done} of {len(lanes)} lane(s) '
                f'not checked. Door: {ALL_DOOR}'
            )
            break
        left, door = outcome
        if not left:
            continue
        tag = ''
        if (own_at is not None or session) and not _yours(lane, own_at, session):
            held_by = owner(lane)
            tag = f' (not yours: {f"session {held_by}" if held_by else "no session"} made it)'
            door = f'lane owner only: {door}' if door else door
        shown = f'. Door: {door}' if door else ''
        said.append(f'LEFTOVER{tag}: lane {lane.as_posix()} ({branch or "detached"}) has {" and ".join(left)}{shown}')
    return said


def _yours(lane: Path, own_at: Path | None, session: str) -> bool:
    """Whether *lane* is the session's: its own tree, or a worktree carrying its creator mark."""
    return (own_at is not None and lane.resolve() == own_at) or (bool(session) and owner(lane) == session)


def lines(cwd: Path, transcript: Path | None, session: str = '') -> list[str]:
    """The stop's lines for *session* (default: the running one) at *cwd* whose transcript is *transcript*.

    Its leftover lanes, then the open-PR reminder of its seat (:func:`cap_lines`).
    """
    counted: list[tuple[str, int | None]] = []
    reader = threading.Thread(target=lambda: counted.append(own_open_prs()), daemon=True)
    reader.start()  # the forge read (itself bounded by CENSUS_BOUND_S) runs beside the census, not before it
    lanes = leftovers(cwd, since=_began(transcript), own=cwd, session=session or me(), budget_s=LANE_BUDGET_S)
    reader.join(CENSUS_BOUND_S)
    seat, count = counted[0] if counted else ('', None)
    return [*lanes, *cap_lines(count, seat=seat)]


def cap_lines(count: int | None, *, seat: str) -> list[str]:
    """One ``WARN`` line when *seat* holds more than :data:`OPEN_PR_CAP` open PRs; none when under or unknown."""
    if count is None or count <= OPEN_PR_CAP:
        return []
    said = (
        f'WARN: seat {seat} holds {count} open PRs, over the cap {OPEN_PR_CAP} (seat goal; D474: a reminder, not a '
        'block). Land or close one before opening more; close a superseded PR with a pointer to its successor'
    )
    return [said]


def seat_open_prs(seat: str, bodies: Callable[[], Iterable[Iterable[str]]], *, bound_s: float) -> int | None:
    """How many open PR *bodies* (one iterable per repository) *seat* stamped; ``None`` past *bound_s* or on failure."""
    found: list[int] = []

    def count() -> None:
        with contextlib.suppress(Exception):  # a reminder: any failure of the read says nothing
            found.append(sum(seat_of(body) == seat for repo in bodies() for body in repo))

    reader = threading.Thread(target=count, daemon=True)
    reader.start()
    reader.join(bound_s)
    return found[0] if found else None


def _declared_open_bodies() -> list[list[str]]:
    """The body of every open PR of every declared ``[repos]`` checkout's forge."""
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 -- the forge only when a seat is named
    from dev_lab.dev.forgepulls import pr_list  # noqa: PLC0415

    return [[pull.body for pull in pr_list(client_for(Path(str(root))))] for root in (section('repos') or {}).values()]


def own_open_prs() -> tuple[str, int | None]:
    """``(seat, open PRs it stamped)`` for this session's seat; ``('', None)`` when no ``$HARNESS_MACHINE`` names it."""
    seat = harness.context().machine
    if not seat:
        return '', None
    return seat, seat_open_prs(seat, _declared_open_bodies, bound_s=CENSUS_BOUND_S)


def _began(transcript: Path | None) -> float:
    """When the session began: its transcript's first stamped entry; never (``inf``) when unread."""
    try:
        with (transcript or Path()).open(encoding='utf-8') as lines:
            for line in itertools.islice(lines, 20):
                stamp = json.loads(line).get('timestamp') if line.strip() else None
                if isinstance(stamp, str):
                    return datetime.fromisoformat(stamp).timestamp()
    except OSError, ValueError, AttributeError:
        pass
    return float('inf')


def main(argv: list[str] | None = None) -> int:
    """:data:`ALL_DOOR`: every lane of the current repository holding leftover state, no budget. Always 0."""
    del argv
    for line in leftovers(Path.cwd(), since=0.0, session=me()):
        emit(line)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

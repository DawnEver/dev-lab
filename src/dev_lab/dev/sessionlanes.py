"""THE SESSION-END LEFTOVER REPORT: a lane this session touched that holds uncommitted or unpushed work, at Stop.

Run by :mod:`dev_lab.dev.machinehooks` at every main-session stop, from the machine's dev-lab environment. A
session's lanes are the worktrees of its repository whose git state (``index``, ``HEAD`` log) moved since the
session began -- the transcript's creation -- plus the session's own tree. The checkout is SHARED (``SHARED-CHECKOUT``):
a concurrent session's lane touched in the same window is reported too, which a report (never a block) may do.

Each line names the lane, what it holds and its door: commit, then push through the retry wrapper.

THE CENSUS HAS A BUDGET (#1542): a box of hundreds of lanes outran the Stop hook's limit, deferring the census every
time. It reads local refs only -- "unpushed" and "never been pushed" are judged against the local remote-tracking refs,
never a fetch or ``ls-remote`` -- checks the session's own lane first, and stops at :data:`LANE_BUDGET_S`, saying how
many lanes went unchecked and :data:`ALL_DOOR`, which runs the census over every lane with no budget.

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
from datetime import datetime
from pathlib import Path
from typing import Final

from lab_commons.config import section

from dev_lab.dev import harness
from dev_lab.dev.branchcensus import unpushed_count
from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgestamp import seat_of
from dev_lab.dev.gitdirs import git_dir
from dev_lab.dev.sessioncheck import main_checkout

__all__ = [
    'ALL_DOOR', 'CENSUS_BOUND_S', 'DOOR', 'LANE_BUDGET_S', 'OPEN_PR_CAP',
    'cap_lines', 'leftovers', 'lines', 'main', 'own_open_prs', 'seat_open_prs',
]  # fmt: skip

#: The most open PRs a seat holds before Stop reminds it (seat goal step 5). D474: a reminder only, never a refusal;
#: the number is pending the user's confirmation.
OPEN_PR_CAP: Final = 5
#: The bound of the Stop census's forge read, in seconds: past it the census says nothing.
CENSUS_BOUND_S: Final = 10.0

#: The leftover census's time budget at Stop, in seconds: well under the hook's 60 s limit with the PR read beside it.
LANE_BUDGET_S: Final = 20.0
#: What lists every lane's leftovers when the budget cut the census short.
ALL_DOOR: Final = 'python -m dev_lab.dev.sessionlanes (every lane of this repository, no budget)'

#: What clears a leftover: commit the edits on the lane's branch, then push it.
DOOR: Final = 'commit it, then python -m dev_lab.dev.netverb -- git push -u origin {branch}'

#: The per-tree git files whose time says the tree was worked in.
_STAMPS: Final = ('index', 'logs/HEAD', 'HEAD')


def _trees(main: Path) -> list[tuple[Path, str]]:
    """``(tree, branch or '')`` of every worktree of *main*'s repository, the main checkout included."""
    found: list[tuple[Path, str]] = []
    for line in (git_out(main, 'worktree', 'list', '--porcelain') or '').splitlines():
        if line.startswith('worktree '):
            found.append((Path(line.removeprefix('worktree ')), ''))
        elif line.startswith('branch refs/heads/') and found:
            found[-1] = (found[-1][0], line.removeprefix('branch refs/heads/'))
    return found


def _touched(tree: Path, since: float) -> bool:
    if not (tree / '.git').exists():  # a missing listed worktree must not inherit its parent's stamps
        return False
    own_dir = git_dir(tree)
    if own_dir is None:
        return False
    stamps = (own_dir / name for name in _STAMPS)
    return any(stamp.is_file() and stamp.stat().st_mtime >= since for stamp in stamps)


def _left(tree: Path, branch: str) -> list[str]:
    found = ['uncommitted changes'] if (git_out(tree, 'status', '--porcelain', '--untracked-files=no') or '') else []
    if branch:
        # Work is unpushed only when no origin branch holds it: a lane that landed and whose branch was deleted
        # (or a fresh lane still at integration) holds nothing to push -- measured on a consumer, a merged lane
        # read "never been pushed".
        ahead = unpushed_count(tree, branch, rev='HEAD') or 0
        if ahead:
            pushed = git_out(tree, 'rev-parse', '--verify', '--quiet', f'refs/remotes/origin/{branch}') is not None
            found.append(f'{ahead} unpushed commit(s)' if pushed else 'never been pushed')
    return found


def leftovers(
    tree: Path,
    *,
    since: float,
    own: Path | None = None,
    budget_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """One line per lane of *tree*'s repository worked in since *since* (or *own*) that holds leftover state.

    Local refs only. With *budget_s*, the census stops once it is spent and closes with one line naming how many
    lanes went unchecked and :data:`ALL_DOOR`; *own* is checked first, so the budget never skips it.
    """
    main = main_checkout(tree)
    if main is None:
        return []
    own_at = own.resolve() if own is not None else None
    lanes = sorted(_trees(main), key=lambda one: one[0].resolve() != own_at)
    deadline = None if budget_s is None else clock() + budget_s
    said: list[str] = []
    for done, (lane, branch) in enumerate(lanes):
        if deadline is not None and clock() >= deadline:
            said.append(
                f'LEFTOVER census stopped at its {budget_s:g} s budget: {len(lanes) - done} of {len(lanes)} lane(s) '
                f'not checked. Door: {ALL_DOOR}'
            )
            break
        if lane.resolve() == main.resolve() and not branch:
            continue  # a detached main checkout is the session start's MAIN-CHECKOUT-ON-INTEGRATION, not a lane
        mine = own_at is not None and lane.resolve() == own_at
        if not (mine or _touched(lane, since)) or not (left := _left(lane, branch)):
            continue
        door = DOOR.format(branch=branch) if branch else 'commit it on a branch (the tree is detached), then push'
        if own is not None and not mine:
            door = f'lane owner only: {door}'
        said.append(f'LEFTOVER: lane {lane.as_posix()} ({branch or "detached"}) has {" and ".join(left)}. Door: {door}')
    return said


def lines(cwd: Path, transcript: Path | None) -> list[str]:
    """The stop's lines for a session at *cwd* whose transcript is *transcript* (its birth: the start).

    Its leftover lanes, then the open-PR reminder of its seat (:func:`cap_lines`).
    """
    seat, count = own_open_prs()
    lanes = leftovers(cwd, since=_began(transcript), own=cwd, budget_s=LANE_BUDGET_S)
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
    for line in leftovers(Path.cwd(), since=0.0):
        print(line)  # noqa: T201 -- the door's whole output
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

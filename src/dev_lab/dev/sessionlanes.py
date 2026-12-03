"""THE SESSION-END LEFTOVER REPORT: a lane this session touched that holds uncommitted or unpushed work, at Stop.

Run by :mod:`dev_lab.dev.machinehooks` at every main-session stop, from the machine's dev-lab environment. A
session's lanes are the worktrees of its repository whose git state (``index``, ``HEAD`` log) moved since the
session began -- the transcript's creation -- plus the session's own tree. The checkout is SHARED (``SHARED-CHECKOUT``):
a concurrent session's lane touched in the same window is reported too, which a report (never a block) may do.

Each line names the lane, what it holds and its door: commit, then push through the retry wrapper. A branch with
nothing beyond what a remote holds is silent (:func:`dev_lab.dev.taskremind.unpublished`).

BOUNDED (HOOK-UNDER-FIVE-SECONDS): measured 2026-12-03 on a 242-worktree checkout, ``git worktree list`` took 12 s,
one ``rev-parse`` per tree to find the touched ones 44 s and the 29 touched lanes' reads 14 s -- past the trampoline's
60 s. The worktrees and their stamps are now read from the common git dir's files (no git process), the touched
lanes are read in parallel, and the whole scan keeps :data:`BUDGET_S`; a lane not read within it is named, cut.
"""

from __future__ import annotations

import itertools
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Final

from dev_lab.dev.agent_wiring import HOOK_TIMEOUT_S
from dev_lab.dev.checkout import git_answer
from dev_lab.dev.sessioncheck import main_checkout
from dev_lab.dev.taskremind import PUSH_DOOR, unpublished

__all__ = ['BUDGET_S', 'DOOR', 'leftovers', 'lines']

#: What clears a leftover: commit the edits on the lane's branch, then push it.
DOOR: Final = 'commit it, then ' + PUSH_DOOR
#: The whole scan's bound, from its start: the hook ceiling (user ruling D24).
BUDGET_S: Final = float(HOOK_TIMEOUT_S)
#: Lanes read at once: each read is a few short git processes.
_WORKERS: Final = 16

#: The per-tree git files whose time says the tree was worked in.
_STAMPS: Final = ('index', 'logs/HEAD', 'HEAD')


class _Cut(Exception):
    """A lane's read passed the scan's deadline."""


def _branch(git_dir: Path) -> str:
    try:
        head = (git_dir / 'HEAD').read_text(encoding='utf-8').strip()
    except OSError:
        return ''
    return head.removeprefix('ref: refs/heads/') if head.startswith('ref: refs/heads/') else ''


def _trees(main: Path) -> list[tuple[Path, Path, str]]:
    """``(tree, its git dir, branch or '')`` of every worktree of *main*'s repository, read from the git dir's files."""
    common = main / '.git'
    found = [(main, common, _branch(common))]
    for git_dir in sorted((common / 'worktrees').glob('*')):
        try:
            tree = Path((git_dir / 'gitdir').read_text(encoding='utf-8').strip()).parent
        except OSError:
            continue
        if tree.is_dir():  # a prunable record names a tree that is gone: nothing to report there
            found.append((tree, git_dir, _branch(git_dir)))
    return found


def _touched(git_dir: Path, since: float) -> bool:
    stamps = (git_dir / name for name in _STAMPS)
    return any(stamp.is_file() and stamp.stat().st_mtime >= since for stamp in stamps)


def _left(tree: Path, branch: str, deadline: float) -> list[str]:
    def git(*args: str) -> tuple[int, str]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _Cut
        out, _ = git_answer(tree, *args, timeout=remaining)
        if out is None and time.monotonic() >= deadline:
            raise _Cut
        return (1, '') if out is None else (0, out.strip())

    code, dirty = git('status', '--porcelain', '--untracked-files=no')
    found = ['uncommitted changes'] if code == 0 and dirty else []
    return found + (unpublished(git, branch) if branch else [])


def _said(lane: Path, branch: str, deadline: float, budget_s: float) -> str | None:
    try:
        left = _left(lane, branch, deadline)
    except _Cut:
        return (
            f'LEFTOVER-CUT: lane {lane.as_posix()} ({branch or "detached"}) was not read: the stop scan passed '
            f'its {budget_s:g} s budget (HOOK-UNDER-FIVE-SECONDS). Door: git -C {lane.as_posix()} status'
        )
    if not left:
        return None
    door = DOOR.format(branch=branch) if branch else 'commit it on a branch (the tree is detached), then push'
    return f'LEFTOVER: lane {lane.as_posix()} ({branch or "detached"}) has {" and ".join(left)}. Door: {door}'


def leftovers(tree: Path, *, since: float, own: Path | None = None, budget_s: float = BUDGET_S) -> list[str]:
    """One line per lane of *tree*'s repository worked in since *since* (or *own*) that holds leftover state.

    The scan keeps *budget_s* from its start; a lane not read within it gets a ``LEFTOVER-CUT`` line instead.
    """
    deadline = time.monotonic() + budget_s
    main = main_checkout(tree)
    if main is None:
        return []
    mine = own.resolve() if own is not None else None
    lanes = [
        (lane, branch)
        for lane, git_dir, branch in _trees(main)
        if not (lane.resolve() == main.resolve() and not branch)  # a detached main: MAIN-CHECKOUT-ON-INTEGRATION
        and (lane.resolve() == mine or _touched(git_dir, since))
    ]
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        said = [
            job.result() for job in [pool.submit(_said, lane, branch, deadline, budget_s) for lane, branch in lanes]
        ]
    return [line for line in said if line]


def lines(cwd: Path, transcript: Path | None) -> list[str]:
    """The stop's leftover lines for a session at *cwd* whose transcript is *transcript* (its birth: the start)."""
    return leftovers(cwd, since=_began(transcript), own=cwd)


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

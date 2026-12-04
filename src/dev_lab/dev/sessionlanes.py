"""THE SESSION-END LEFTOVER REPORT: a lane this session touched that holds uncommitted or unpushed work, at Stop.

Run by :mod:`dev_lab.dev.machinehooks` at every main-session stop, from the machine's dev-lab environment. A
session's lanes are the worktrees of its repository whose git state (``index``, ``HEAD`` log) moved since the
session began -- the transcript's creation -- plus the session's own tree. The checkout is SHARED (``SHARED-CHECKOUT``):
a concurrent session's lane touched in the same window is reported too, which a report (never a block) may do.

Each line names the lane, what it holds and its door: commit, then push through the retry wrapper.
"""

from __future__ import annotations

import itertools
import json
from datetime import datetime
from pathlib import Path
from typing import Final

from dev_lab.dev.branchcensus import unpushed_count
from dev_lab.dev.checkout import git_out
from dev_lab.dev.gitdirs import git_dir
from dev_lab.dev.sessioncheck import main_checkout

__all__ = ['DOOR', 'leftovers', 'lines']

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


def leftovers(tree: Path, *, since: float, own: Path | None = None) -> list[str]:
    """One line per lane of *tree*'s repository worked in since *since* (or *own*) that holds leftover state."""
    main = main_checkout(tree)
    if main is None:
        return []
    said: list[str] = []
    for lane, branch in _trees(main):
        if lane.resolve() == main.resolve() and not branch:
            continue  # a detached main checkout is the session start's MAIN-CHECKOUT-ON-INTEGRATION, not a lane
        mine = own is not None and lane.resolve() == own.resolve()
        if not (mine or _touched(lane, since)) or not (left := _left(lane, branch)):
            continue
        door = DOOR.format(branch=branch) if branch else 'commit it on a branch (the tree is detached), then push'
        if own is not None and not mine:
            door = f'lane owner only: {door}'
        said.append(f'LEFTOVER: lane {lane.as_posix()} ({branch or "detached"}) has {" and ".join(left)}. Door: {door}')
    return said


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

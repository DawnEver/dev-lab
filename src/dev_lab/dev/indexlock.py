"""A GIT INDEX LOCK NOTHING HOLDS IS CLEARED: ``python -m dev_lab.dev.indexlock [--root R | reap --lane L]``.

A hook killed at its deadline can leave ``.git/index.lock`` (or a worktree's ``.git/worktrees/<name>/index.lock``)
behind with no git process holding it, and every later git change in that tree refuses on it ("Unable to create
... index.lock: File exists"). A ``packed-refs.lock`` left the same way refuses every branch deletion and pruning
fetch of the repository. :func:`clear` removes such locks of a repository and every worktree of it when it is
older than :data:`BOUND_S` (a live git verb writes and renames it within seconds) AND no git process runs in the
repository (a git process whose working directory the census cannot read counts as running there). The reaper
(:mod:`dev_lab.dev.reap`) runs it for its checkout.

ONE LANE: ``python -m dev_lab.dev.indexlock reap --lane <worktree>`` (:func:`reap`) clears only that worktree's own
locks -- its ``index.lock``, its ``HEAD.lock`` and the lock of the branch it has checked out -- each when zero-byte
or older than :data:`BOUND_S`, and only while no live process -- git included -- works in, executes from or reads
that worktree (the liverun census, :func:`dev_lab.dev.liverun.removal_holders`). Every other lane's locks stay
untouched, so a live verb elsewhere is safe; the index itself is never touched, so staged files survive.
:func:`remedy` -- the door a git refusal on a lock names -- names this lane door.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final

from lab_commons.census import Process, processes
from lab_commons.log import emit

from dev_lab.dev.checkout import git_out

__all__ = ['BOUND_S', 'DOOR', 'LANE_DOOR', 'clear', 'git_running', 'lane_locks', 'locks', 'main', 'reap', 'remedy']

#: Older than this, a lock is no live verb's: git holds the index lock for the length of one write.
BOUND_S: Final = 300.0
DOOR: Final = 'python -m dev_lab.dev.indexlock --root <checkout>'
LANE_DOOR: Final = 'python -m dev_lab.dev.indexlock reap --lane <worktree>'
_REFUSAL: Final = re.compile(r"Unable to create '[^']*(index|packed-refs)\.lock': File exists")


def _common(root: Path) -> Path | None:
    said = git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path(said.strip()) if said and said.strip() else None


def locks(common: Path) -> tuple[tuple[Path, Path], ...]:
    """Every (index or packed-refs lock, its working tree) of the repository whose common git dir is *common*."""
    found = [(common / name, common.parent) for name in ('index.lock', 'packed-refs.lock')]
    for admin in sorted((common / 'worktrees').glob('*')) if (common / 'worktrees').is_dir() else ():
        try:
            tree = Path((admin / 'gitdir').read_text(encoding='utf-8').strip()).parent
        except OSError:
            tree = admin
        found.append((admin / 'index.lock', tree))
    return tuple(found)


def _is_git(one: Process) -> bool:
    return re.split(r'[\/]', one.executable)[-1].lower() in {'git', 'git.exe'}


def _inside(cwd: str, trees: Iterable[Path]) -> bool:
    if not cwd:
        return True
    here = Path(cwd).resolve()
    return any(here == tree or tree in here.parents for tree in (t.resolve() for t in trees))


def git_running(trees: Iterable[Path], census: Callable[[], Iterable[Process]] = processes) -> Process | None:
    """A git process working in any of *trees* (an unreadable working directory counts); ``None`` when none does."""
    trees = tuple(trees)
    return next((one for one in census() if _is_git(one) and _inside(one.cwd, trees)), None)


def clear(
    root: Path, *, census: Callable[[], Iterable[Process]] = processes, now: float | None = None
) -> tuple[str, ...]:
    """Remove each lock of *root*'s repository past :data:`BOUND_S` that no git process may hold; what was done."""
    common = _common(root)
    if common is None:
        return ()
    now = time.time() if now is None else now
    found = locks(common)
    old: list[tuple[Path, float]] = []
    for lock, _tree in found:
        try:
            age = now - lock.stat().st_mtime
        except OSError:
            continue
        if age > BOUND_S:
            old.append((lock, age))
    if not old:
        return ()
    trees = [common.parent, *(tree for _, tree in found)]
    if running := git_running(trees, census):
        return tuple(f'kept     {lock}  (a git process runs in this repo: pid {running.pid})' for lock, _ in old)
    lines: list[str] = []
    for lock, age in old:
        try:
            lock.unlink()
        except OSError as exc:
            lines.append(f'kept     {lock}  ({exc})')
            continue
        lines.append(f'cleared  {lock}  ({age / 60:.0f} min old, no git process in this repo)')
    return tuple(lines)


def lane_locks(lane: Path) -> tuple[Path, ...]:
    """The locks worktree *lane* owns: its index and HEAD locks, and the lock of the branch it has checked out."""
    said = git_out(lane, 'rev-parse', '--absolute-git-dir')
    if not said or not said.strip():
        return ()
    admin = Path(said.strip())
    owned = [admin / 'index.lock', admin / 'HEAD.lock']
    try:
        head = (admin / 'HEAD').read_text(encoding='utf-8').strip()
    except OSError:
        head = ''
    if head.startswith('ref: refs/') and (common := _common(lane)) is not None:
        owned.append(common / f'{head.removeprefix("ref: ")}.lock')
    return tuple(owned)


def _family(table: Iterable[Process], me: int) -> set[int]:
    """*me*, every ancestor and every descendant: the reap's own launch (``uv run``, a shell) and its children.

    None of them writes the lane's index while the reap runs -- an ancestor waits on it, a child is its own probe
    -- so counting one refused the reap with a pid gone by the next run (a downstream incident, 2026-12).
    """
    rows = tuple(table)
    parent = {one.pid: one.ppid for one in rows}
    below, grew = {me}, True
    while grew:
        grew = False
        for one in rows:
            if one.ppid in below and one.pid not in below and one.pid != one.ppid:
                below.add(one.pid)
                grew = True
    above: set[int] = set()
    at = me
    while (up := parent.get(at)) is not None and up not in above and up not in below:
        above.add(up)
        at = up
    return below | above


def reap(
    lane: Path,
    *,
    census: Callable[[], Iterable[Process]] | None = None,
    now: float | None = None,
    me: int | None = None,
) -> tuple[str, ...]:
    """Remove each lock *lane* owns that is zero-byte or past :data:`BOUND_S` while nothing occupies *lane*."""
    now = time.time() if now is None else now
    stale: list[tuple[Path, str]] = []
    for lock in lane_locks(lane):
        try:
            seen = lock.stat()
        except OSError:
            continue
        if seen.st_size == 0 or now - seen.st_mtime > BOUND_S:
            why = 'zero-byte' if seen.st_size == 0 else f'{(now - seen.st_mtime) / 60:.0f} min old'
            stale.append((lock, why))
    if not stale:
        return ()
    from dev_lab.dev import liverun  # noqa: PLC0415 -- indexlock.remedy is on the hook path; only a reap pays for liverun

    table = tuple((census or processes)())
    family = _family(table, os.getpid() if me is None else me)
    held = [one for one in liverun.removal_holders(lane, census=lambda: table, me=me) if one.pid not in family]
    if held:
        who = f'pid {held[0].pid}: {held[0].command_line or held[0].executable}'
        return tuple(f'kept     {lock}  (a live process holds this lane: {who})' for lock, _ in stale)
    lines: list[str] = []
    for lock, why in stale:
        try:
            lock.unlink()
        except OSError as exc:
            lines.append(f'kept     {lock}  ({exc})')
            continue
        lines.append(f'cleared  {lock}  ({why}, nothing holds this lane)')
    return tuple(lines)


def remedy(text: str) -> str:
    """The door for git's refusal on a left-behind index or packed-refs lock in *text*; ``''`` when it is neither."""
    found = _REFUSAL.search(text)
    if found is None:
        return ''
    if found[1] == 'packed-refs':
        return (
            f'INDEX-LOCK: git refused on the packed-refs.lock of the whole repository. One a killed git left behind '
            f'(older than {BOUND_S:g} s, no git process in the repository) is cleared by: {DOOR}'
        )
    return (
        f'INDEX-LOCK: git refused on an index.lock. One a killed hook left behind (zero-byte or older than '
        f'{BOUND_S:g} s, no live process in the worktree) is cleared for that worktree alone by: {LANE_DOOR}'
    )


def main(argv: list[str] | None = None) -> int:
    """Clear the left-behind index locks of the checkout, or ``reap --lane`` one worktree's; exit 0 when nothing."""
    args_in = list(sys.argv[1:] if argv is None else argv)
    if args_in[:1] == ['reap']:
        lane_parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.indexlock reap', description=reap.__doc__)
        lane_parser.add_argument('--lane', type=Path, required=True, help='the one worktree whose locks to clear')
        lane = lane_parser.parse_args(args_in[1:]).lane
        for line in reap(lane, census=processes) or (f'nothing stale in {lane}',):
            emit(line)
        return 0
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.indexlock', description=main.__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='a checkout of the repository (default: cwd)')
    args = parser.parse_args(args_in)
    for line in clear(args.root):
        emit(line)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

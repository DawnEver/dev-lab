"""A BACKGROUND RUN: a detached interpreter, a per-repo lock, and the checkout it runs for.

The library the background hooks share (dev-lab #640: a hook imports no sibling hook's internals). The reclaim
(:mod:`dev_lab.dev.reclaimrun`), the shell reaper, the venv follower, the PR watcher and the landed-branch sweep each
detach a run that outlives the hook and opens no window, and serialize it on a lock in the repo's git COMMON dir,
which every worktree of the repo shares.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.liveness import creation_stamp, still_the_same_process

from dev_lab.dev.checkout import git_out, worktrees
from dev_lab.dev.venvpointer import current_interpreter

__all__ = ['RECLAIM_LOCK', 'STALE_LOCK_S', 'common_dir', 'detach_argv', 'held', 'holder', 'main_checkout', 'repo_main']

#: The per-repo reclaim lock: the reclaim and an approved branch delete serialize on it.
RECLAIM_LOCK: Final = 'dev-lab-reclaim.lock'
#: A lock this old belongs to a run that died, whatever its record says; the next run takes it over.
STALE_LOCK_S: Final = 6 * 3600.0
#: Windows: no console window, its own process group, out of the hook runner's job (``subprocess`` names).
_DETACHED: Final = 0x08000000 | 0x00000200
_BREAKAWAY: Final = 0x01000000


def main_checkout(cwd: Path) -> Path | None:
    """The top of the MAIN checkout *cwd* lies in; ``None`` in a linked worktree or outside git."""
    out = git_out(cwd, 'rev-parse', '--path-format=absolute', '--git-dir', '--git-common-dir', '--show-toplevel')
    match (out or '').splitlines():
        case [git_dir, common, top] if Path(git_dir).resolve() == Path(common).resolve():
            return Path(top).resolve()
        case _:
            return None


def repo_main(cwd: Path) -> Path | None:
    """The MAIN checkout of the repository *cwd* lies in, from any of its trees; ``None`` outside git."""
    trees = worktrees(cwd) if cwd.is_dir() else None
    return trees[0][0].resolve() if trees else None


def common_dir(root: Path) -> Path:
    """*root*'s git COMMON dir, the one every worktree of the repo shares (where its per-repo locks live)."""
    out = git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path((out or '').strip() or root / '.git')


def holder(lock: Path) -> str | None:
    """Who holds *lock* -- ``'pid <n> since <time>'`` -- or ``None`` when no LIVE process does.

    The record is ``<pid> <creation stamp>``; a holder whose pid is gone, or whose pid now names a different process
    (:func:`lab_commons.liveness.still_the_same_process`), holds nothing. A record that cannot be read yet (a holder
    between its create and its write) cannot disprove a holder, so it is held.
    """
    try:
        since = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(lock.stat().st_mtime))
        words = lock.read_bytes().decode('ascii', 'replace').split()
    except OSError:
        return None if not lock.exists() else 'an unreadable record'
    match words:
        case [pid, *created] if pid.isdigit() and all(c.isdigit() for c in created[:1]):
            stamp = int(created[0]) if created else None
            return f'pid {pid} since {since}' if still_the_same_process(int(pid), stamp) else None
        case _:
            return f'an unwritten record since {since}'


@contextlib.contextmanager
def held(
    root: Path, *, name: str = RECLAIM_LOCK, stale_s: float = STALE_LOCK_S, at: Path | None = None
) -> Generator[bool]:
    """Hold *root*'s lock *name* for the block; yields ``False`` (and holds nothing) while a LIVE run has it.

    *at* is the lock file itself, for a lock that belongs to one checkout rather than to the repository. A lock whose
    recorded holder is dead (:func:`holder`) or older than *stale_s* is a crashed run's and is taken over.
    """
    lock = at or common_dir(root) / name
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > stale_s or holder(lock) is None:
                    lock.unlink()
                    continue
            yield False
            return
        os.write(fd, f'{os.getpid()} {creation_stamp(os.getpid()) or ""}\n'.encode())
        os.close(fd)
        try:
            yield True
        finally:
            lock.unlink(missing_ok=True)
        return
    yield False


def detach_argv(root: Path, args: list[str], *, python: Path | None = None) -> bool:
    """Start *python* (default: this interpreter) with *args* in *root*, opening no window; whether it OUTLIVES us.

    This interpreter as its checkout's CURRENT environment has it (:func:`dev_lab.dev.venvpointer.current_interpreter`):
    a run detached by a process from a legacy ``.venv`` or an older ``.venvs/<name>`` never holds that one again.

    ``False`` when Windows refused the breakaway: the run still starts, but inside this process's job, and a job closed
    on its owner's exit ends it with the owner (#1002: a hook's bootstrap died with git and left its build half done).
    A caller whose run must finish does not count on it then.
    """
    argv = [current_interpreter() if python is None else str(python), *args]
    quiet: dict[str, Any] = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
    if sys.platform != 'win32':
        _door.popen(argv, cwd=root, outlive=True, **quiet)  # its own session, never one of the door's groups
        return True
    try:  # outlive: the door adds the breakaway and never ties the run to its kill-on-close job
        _door.popen(argv, cwd=root, outlive=True, creationflags=_DETACHED | _BREAKAWAY, **quiet)
    except OSError:  # the job forbids breakaway: still detached from the console and the process group
        _door.popen(argv, cwd=root, creationflags=_DETACHED, **quiet)
        return False
    return True

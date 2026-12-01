"""A GIT INDEX LOCK NOTHING HOLDS IS CLEARED: ``python -m dev_lab.dev.indexlock [--root R]``.

A hook killed at its deadline can leave ``.git/index.lock`` (or a worktree's ``.git/worktrees/<name>/index.lock``)
behind with no git process holding it, and every later git change in that tree refuses on it ("Unable to create
... index.lock: File exists"). :func:`clear` removes such a lock of a repository and every worktree of it when it is
older than :data:`BOUND_S` (a live git verb writes and renames it within seconds) AND no git process runs in the
repository (a git process whose working directory the census cannot read counts as running there). The reaper
(:mod:`dev_lab.dev.reap`) runs it for its checkout; :func:`remedy` is the door a git refusal on a lock names.
"""

from __future__ import annotations

import argparse
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final

from lab_commons.census import Process, processes
from lab_commons.log import emit

from dev_lab.dev.checkout import git_out

__all__ = ['BOUND_S', 'DOOR', 'clear', 'locks', 'main', 'remedy']

#: Older than this, a lock is no live verb's: git holds the index lock for the length of one write.
BOUND_S: Final = 300.0
DOOR: Final = 'python -m dev_lab.dev.indexlock --root <checkout>'
_REFUSAL: Final = re.compile(r"Unable to create '[^']*index\.lock': File exists")


def _common(root: Path) -> Path | None:
    said = git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path(said.strip()) if said and said.strip() else None


def locks(common: Path) -> tuple[tuple[Path, Path], ...]:
    """Every (index lock path, its working tree) of the repository whose common git dir is *common*."""
    found = [(common / 'index.lock', common.parent)]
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


def clear(
    root: Path, *, census: Callable[[], Iterable[Process]] = processes, now: float | None = None
) -> tuple[str, ...]:
    """Remove each index lock of *root*'s repository past :data:`BOUND_S` no git process may hold; what was done."""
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
    if running := [one for one in census() if _is_git(one) and _inside(one.cwd, trees)]:
        return tuple(f'kept     {lock}  (a git process runs in this repo: pid {running[0].pid})' for lock, _ in old)
    lines: list[str] = []
    for lock, age in old:
        try:
            lock.unlink()
        except OSError as exc:
            lines.append(f'kept     {lock}  ({exc})')
            continue
        lines.append(f'cleared  {lock}  ({age / 60:.0f} min old, no git process in this repo)')
    return tuple(lines)


def remedy(text: str) -> str:
    """The door for git's refusal on a left-behind index lock in *text*; ``''`` when *text* is no such refusal."""
    if not _REFUSAL.search(text):
        return ''
    return (
        f'INDEX-LOCK: git refused on an index.lock. One a killed hook left behind (older than {BOUND_S:g} s, no git '
        f'process in the repo) is cleared by: {DOOR}'
    )


def main(argv: list[str] | None = None) -> int:
    """Clear the left-behind index locks of the checkout; exit 0 (nothing to clear is no failure)."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.indexlock', description=main.__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='a checkout of the repository (default: cwd)')
    args = parser.parse_args(argv)
    for line in clear(args.root):
        emit(line)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""WHO HOLDS AN ACCOUNT'S FILES -- the reading beside a ``lacking files`` refusal (v1 #1 61252).

A cluster seat that refused a part ``lacking files (N asked, M free)`` said nothing of who held them, so the wait
read as a silent stall. This counts each ``runs/<sha>`` (its tree within) and ``envs/<key>`` under the account
root, largest first, as ``find | wc -l`` would; what retention then deletes is :mod:`dev_lab.dev.retentionplan`'s.
"""

from __future__ import annotations

from pathlib import Path

from lab_commons.hpc.layout import RootUndeclared, local_root

__all__ = ['account_files_held', 'files_held']


def _entries(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.is_dir() else []


def _files_in(path: Path) -> int:
    """Entries at and under *path*, as ``find <path> | wc -l`` counts them (the file quota counts inodes)."""
    return 1 + sum(len(dirs) + len(files) for _, dirs, files in path.walk())


def files_held(root: Path, *, top: int = 6) -> str:
    """Who holds the account's files: each ``runs/<sha>`` (its tree within) and ``envs/<key>``, largest first.

    Named beside a ``lacking files`` refusal (v1 #1 61252), so its reader sees which runs or envs to reclaim.
    """
    held = [(f'runs/{run.name[:12]}', run) for run in _entries(root / 'runs') if run.is_dir()]
    held += [(f'envs/{env.name}', env) for env in _entries(root / 'envs') if env.is_dir()]
    if not held:
        return 'held by nothing under the account root'
    counted = sorted(((_files_in(path), name) for name, path in held), key=lambda one: (-one[0], one[1]))
    named = ', '.join(f'{name} {count} files' for count, name in counted[:top])
    rest = sum(count for count, _ in counted[top:])
    return f'held by {named}' + (f', {len(counted) - top} more {rest} files' if rest else '')


def account_files_held() -> str:
    """:func:`files_held` of the account this runs on; ``''`` off an account (no ``LAB_ROOT``)."""
    try:
        return files_held(Path(local_root().root))
    except RootUndeclared:
        return ''

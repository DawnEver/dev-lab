"""WHO HOLDS AN ACCOUNT'S FILES -- the reading beside a ``lacking files`` refusal (v1 #1 61252).

A cluster seat that refused a part ``lacking files (N asked, M free)`` said nothing of who held them, so the wait
read as a silent stall. This counts each ``runs/<sha>`` (its tree within) and ``envs/<key>`` under the account
root, largest first, as ``find | wc -l`` would; what retention then deletes is :mod:`dev_lab.dev.retentionplan`'s.

v1 2026-12-07: a part waited 6 h on ``lacking files ... held by envs/d06c8a77`` with no door. The line now names it
FIRST (a cut description still shows it): the account's own retention through the workstation verb
(:mod:`dev_lab.dev.hpcaccount.storage`) -- its dry run says why each env is kept (a served repo's current build, a
run proven in flight, younger than ``min_age``, or an unprovable reference), ``--apply`` reclaims, ``--census``
counts the home -- and each env's age, so a stale holder reads as stale.
"""

from __future__ import annotations

import getpass
from datetime import UTC, datetime
from pathlib import Path

from lab_commons.hpc.layout import RootUndeclared, local_root

__all__ = ['account_files_held', 'door', 'files_held']


def _entries(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.is_dir() else []


def _files_in(path: Path) -> int:
    """Entries at and under *path*, as ``find <path> | wc -l`` counts them (the file quota counts inodes)."""
    return 1 + sum(len(dirs) + len(files) for _, dirs, files in path.walk())


def door(account: str) -> str:
    """The reclaim door of *account*, run from a box that reaches it: the retention dry run, then ``--apply``."""
    verb = f'python -m dev_lab.dev.hpcaccount retention --account {account}'
    return f'door: {verb} (dry run: why each env is kept; --apply reclaims; --census counts the home)'


def _touched(path: Path, now: datetime) -> str:
    days = (now.timestamp() - path.stat().st_mtime) / 86400
    return f'touched {int(days)} d ago' if days >= 1 else f'touched {int(days * 24)} h ago'


def files_held(root: Path, *, account: str, now: datetime, top: int = 6) -> str:
    """The door, then who holds the account's files: each ``runs/<sha>`` and ``envs/<key>`` (its age), largest first.

    Named beside a ``lacking files`` refusal (v1 #1 61252), so its reader sees which runs or envs to reclaim and how.
    """
    held = [(f'runs/{run.name[:12]}', run) for run in _entries(root / 'runs') if run.is_dir()]
    held += [(f'envs/{env.name}', env) for env in _entries(root / 'envs') if env.is_dir()]
    if not held:
        return f'{door(account)}; held by nothing under the account root (--census names what is outside it)'
    counted = sorted(((_files_in(path), name, path) for name, path in held), key=lambda one: (-one[0], one[1]))
    named = ', '.join(
        f'{name} {count} files' + (f' ({_touched(path, now)})' if name.startswith('envs/') else '')
        for count, name, path in counted[:top]
    )
    rest = sum(count for count, _, _ in counted[top:])
    return f'{door(account)}; held by {named}' + (f', {len(counted) - top} more {rest} files' if rest else '')


def account_files_held() -> str:
    """:func:`files_held` of the account this runs on; ``''`` off an account (no ``LAB_ROOT``)."""
    try:
        return files_held(Path(local_root().root), account=getpass.getuser(), now=datetime.now(UTC))
    except RootUndeclared:
        return ''

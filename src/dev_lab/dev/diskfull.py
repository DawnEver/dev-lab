"""DISK-FULL: a write that failed for want of space is ONE named refusal -- the volume, its holders, the door.

THE INCIDENT (v1 #2743, 2026-12-04; probably v1 #2377 too). A seat's profile disk filled with 10 GiB of abandoned
``.venvs/*.building`` kits and the seat stopped dead: ``dep`` died on ``[Errno 28] No space left on device`` and the
box ledger on ``sqlite3.OperationalError: database or disk is full``, each a traceback naming neither what held the
space nor the door that frees it (``python -m dev_lab.dev.venvprune --apply``, which cleared it).

ONE MAPPING. :func:`caused` recognizes every shape a full volume takes -- ``errno`` ENOSPC, Windows
ERROR_DISK_FULL (112) and ERROR_HANDLE_DISK_FULL (39), and the words a child or SQLite prints (the ``disk-full`` row of
:mod:`dev_lab.dev._netverb_rows`, the one list of them) -- anywhere in an exception's chain. A child that printed
them reaches the same place: :func:`dev_lab.dev._dep_network.run_change` raises :class:`DiskFull`. The entry points
that write -- ``dep`` (bootstrap, sync, the venv publish and the box seat it claims) and ``verify`` (its box run) --
turn such an exception into :func:`refusal`, never a traceback.

A TREE WRITE (a ``git worktree add``, ``checkout`` or ``switch``) that ran out of space is answered by
:func:`tree_refusal` from the walls hook: the volume, its free space, and the doors that free whole trees
(``worktrees --prune`` for landed ones, ``--reap-orphans`` for homes git lists nowhere).

THE REFUSAL names the volume and its free space, the largest reclaimable holders by venvprune's own judgment
(abandoned builds and superseded environments across the checkout's family), the door, and the holders outside
``.venvs/`` with how to measure them (SQLite's temp volume, a per-user quota). It removes nothing: the door does.
"""

from __future__ import annotations

import errno
import shutil
import sys
from pathlib import Path
from typing import Final

from lab_commons.census import processes

from dev_lab.dev import venvprune
from dev_lab.dev._netverb_rows import REMEDIES, ROWS
from dev_lab.dev.liverun import Census
from dev_lab.dev.netverb import sanitized_tail

__all__ = ['RULE', 'DiskFull', 'caused', 'refusal', 'tree_refusal']

RULE: Final = 'DISK-FULL'
#: Windows ERROR_DISK_FULL and ERROR_HANDLE_DISK_FULL: an ``OSError.winerror`` whose ``errno`` may not say ENOSPC.
_WINERRORS: Final = frozenset({112, 39})
#: What a full volume prints: the ``disk-full`` row netverb classifies a child's output by.
_SAID: Final = next(patterns for name, _retryable, patterns in ROWS if name == 'disk-full')
#: How many holders the refusal names, largest first.
_HOLDERS: Final = 5


class DiskFull(OSError):
    """A child process failed writing to a full volume; its own words are the message."""

    @classmethod
    def of(cls, output: str) -> DiskFull:
        """From a child's *output*: its first line naming the full volume (credentials masked), else its tail."""
        named = next((line for line in output.splitlines() if any(p in line.lower() for p in _SAID)), '')
        return cls(errno.ENOSPC, sanitized_tail(named or output, 3))


def _one(exc: BaseException) -> bool:
    windows_full = sys.platform == 'win32' and isinstance(exc, OSError) and exc.winerror in _WINERRORS
    if isinstance(exc, OSError) and (exc.errno == errno.ENOSPC or windows_full):
        return True
    text = str(exc).lower()
    return any(pattern in text for pattern in _SAID)


def caused(exc: BaseException) -> bool:
    """Whether *exc*, its cause or context chain, or a member of an exception group, is a full volume."""
    seen: set[int] = set()
    todo = [exc]
    while todo:
        one = todo.pop()
        if id(one) in seen:
            continue
        seen.add(id(one))
        if _one(one):
            return True
        todo.extend(e for e in (one.__cause__, one.__context__) if e is not None)
        members: tuple[BaseException, ...] = one.exceptions if isinstance(one, BaseExceptionGroup) else ()
        todo.extend(members)
    return False


def _gib(size: int) -> str:
    return f'{size / 2**30:.2f} GiB'


def _volume(root: Path) -> str:
    """The volume *root* sits on, with its free space; measured, or why it could not be."""
    here = next((p for p in (root, *root.parents) if p.exists()), root)
    name = here.resolve().anchor or str(here)
    try:
        usage = shutil.disk_usage(here)
    except OSError as exc:
        return f'{name} (free space unmeasured: {exc})'
    return f'{name} has {_gib(usage.free)} free of {_gib(usage.total)}'


def _holders(family: Path, census: Census) -> list[str]:
    """The largest environments venvprune would reclaim under *family*: abandoned builds and superseded ones."""
    table = tuple(census())
    rows: list[tuple[venvprune.Row, str]] = []
    for root in venvprune.checkouts([family]):
        rows += [(row, 'abandoned build') for row in venvprune.builds(root, census=lambda: table) if not row.keep]
        rows += [(row, 'superseded') for row in venvprune.plan(root, census=lambda: table) if not row.keep]
    rows.sort(key=lambda pair: -pair[0].bytes)
    return [f'{row.env} {_gib(row.bytes)} ({why})' for row, why in rows[:_HOLDERS]]


def refusal(exc: BaseException, root: Path, *, census: Census = processes) -> str:
    """The DISK-FULL line for *exc* hit while writing for the checkout *root*: volume, holders, door."""
    root = Path(root)
    family = venvprune.family_dir(root)
    try:
        holders = _holders(family, census)
    except OSError as unread:  # the census or a walk failed: the refusal still names the door
        holders = [f'unlisted ({unread})']
    held = '; '.join(holders) or f'none under the .venvs/ of {family}'
    return (
        f'{RULE}: a write failed for want of space ({exc}). {_volume(root)}. '
        f'Largest reclaimable environments (venvprune): {held}. '
        f'Door: {sys.executable} -m dev_lab.dev.venvprune --apply {family} (its dry run without --apply lists every '
        f'environment it keeps and why), then rerun. Space held elsewhere: {REMEDIES["disk-full"]}'
    )


def tree_refusal(text: str, root: Path) -> str:
    """The DISK-FULL line for a worktree add or checkout whose output *text* says the volume of *root* is full.

    ``''`` when *text* names no full volume. The doors free whole trees: ``worktrees --prune`` removes landed ones,
    ``--reap-orphans`` the homes git lists nowhere.
    """
    said = next((line.strip() for line in text.splitlines() if any(p in line.lower() for p in _SAID)), '')
    if not said:
        return ''
    door = f'{sys.executable} -m dev_lab.dev.worktrees'
    return (
        f'{RULE}: a worktree add or checkout failed for want of space ({said}). {_volume(Path(root))}. '
        f'Door: {door} --prune (removes landed trees), then {door} --reap-orphans (homes git lists nowhere), '
        f'then rerun. Space held elsewhere: {REMEDIES["disk-full"]}'
    )

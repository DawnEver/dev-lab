"""WHETHER AN ORPHAN IS THIS SESSION'S TO STOP: every condition judged, every failed one named.

Split from :mod:`dev_lab.dev.stoprun` (2026-11-28). An orphan -- its parent gone -- is stoppable when it holds no box
claim and EITHER its command line is a declared orphan role (:func:`~dev_lab.dev.stopsignatures.orphan_role`) OR it is
an ORPHAN OF THIS CHECKOUT, which takes all three of:

* PLACE -- the root's OWN cwd lies in the caller's checkout under a regenerable tree (:data:`CWD_TREES`, which is
  :data:`dev_lab.dev.layout.NO_COPY_ROOTS`), or its executable under ``scratch/`` (:data:`EXECUTABLE_TREES`: ``output/``
  holds shared built artifacts, a native dll every session loads). The root's place only, never a descendant's:
  measured 2026-11-28, 149 of 479 processes on a workstation had a gone parent, ``explorer.exe`` and every agent
  session's ``node.exe`` among them. Both sides are compared normalized alike (:func:`normalized`);
* OWNERSHIP -- place is not ownership (dev-lab #1128 review): every worktree's and forge producer's output resolves to
  the MAIN checkout's ``output/`` (``dev_lab.dev.storage.kind_root``), and a vendor server whose launcher exits by
  design has a dead parent there while another session's controller holds its claim. So the root's own environment
  must name THIS session (:func:`dev_lab.dev.procenv.same_session`: every identity key of the caller, a native
  harness id among them, equal in the orphan's environment block);
* NO LIVE HOLDER THAT COULD OWN IT -- the reaper's rule (``docs-src/dev/orphans.md``): a live claim in the box ledger
  or a live run in the forge intent journal (:mod:`dev_lab.dev.forgeintent`) refuses, unless its holder's
  environment provably names ANOTHER session -- a process inherits its creator's environment, so an orphan carrying
  this session's identity cannot be the child of another session's controller. A holder of this session, a forge
  producer (it carries no session) or an unreadable one refuses.

An output root bound elsewhere by a machine (``[storage] roots.output``) is outside the checkout and not covered.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

from dev_lab.dev.gitdirs import checkout_of
from dev_lab.dev.harness import Session
from dev_lab.dev.layout import NO_COPY_ROOTS
from dev_lab.dev.procenv import another_session, names_a_session, same_session
from dev_lab.dev.proctable import INIT, CreationClock, Proc, Snapshot, subtree
from dev_lab.dev.stopsignatures import BUILTIN_ORPHANS, TABLE, orphan_role

__all__ = [
    'CWD_TREES',
    'EXECUTABLE_TREES',
    'KILL_GRACE_S',
    'Holder',
    'Place',
    'Verdict',
    'changed',
    'judge',
    'normalized',
    'regenerable_place',
    'stop_root_first',
]

#: Where an orphan's own cwd places it in this checkout: what a program regenerates, and the one-off sink.
CWD_TREES: Final = NO_COPY_ROOTS
#: Where its executable may: the one-off sink only -- ``output/`` holds built artifacts every session shares.
EXECUTABLE_TREES: Final = ('scratch',)
#: How long a stopped orphan member may take to exit before it is reported still alive, in seconds.
KILL_GRACE_S: Final = 10.0
_UNC: Final = '\\\\?\\UNC\\'
_VERBATIM: Final = '\\\\?\\'


class Place(NamedTuple):
    """Where an orphan's root sits: the place that admits it, or why each of its paths does not."""

    found: str | None
    misses: tuple[str, ...]


class Holder(NamedTuple):
    """A live holder of this box: a claim in the ledger, or a forge run in the intent journal."""

    pid: int
    what: str


class Verdict(NamedTuple):
    """An orphan's judgment: the admitting line, or every condition that failed; ``by_place`` for this checkout's."""

    admitted: str | None
    failed: tuple[str, ...]
    by_place: bool = False


def normalized(path: str | os.PathLike[str]) -> str:
    """*path* as the filesystem compares it: verbatim prefix dropped, symlinks resolved, case folded where it folds."""
    text = os.fspath(path)
    if os.name == 'nt' and text[: len(_UNC)].upper() == _UNC:
        text = '\\\\' + text[len(_UNC) :]
    elif os.name == 'nt' and text.startswith(_VERBATIM):
        text = text[len(_VERBATIM) :]
    return os.path.normcase(os.path.realpath(text))


def _head(at: str, top: str) -> str | None:
    """The first part of *at* below *top* (``.`` for *top* itself), or ``None`` when *at* is not inside it."""
    try:
        inside = os.path.commonpath([at, top]) == top
    except ValueError:  # another drive
        return None
    return next(iter(Path(os.path.relpath(at, top)).parts), os.curdir) if inside else None


def _elsewhere(path: str, trees: Sequence[str]) -> str:
    """The door when *path* is in ANOTHER checkout's regenerable tree: run from there."""
    owner = checkout_of(Path(path))
    head = _head(normalized(path), normalized(owner)) if owner is not None else None
    return f' -- it is in {owner}`s {head}/: run with --repo {owner}' if head in trees else ''


def regenerable_place(checkout: Path, cwd: str | None, executable: str | None) -> Place:
    """Whether the root`s *cwd* (:data:`CWD_TREES`) or *executable* (:data:`EXECUTABLE_TREES`) is in *checkout*."""
    top = normalized(checkout)
    misses: list[str] = []
    for label, path, trees in (('cwd', cwd, CWD_TREES), ('executable', executable, EXECUTABLE_TREES)):
        if not path:
            misses.append(f'its {label} is unreadable')
            continue
        at = normalized(path)
        head = _head(at, top)
        names = ', '.join(f'{tree}/' for tree in trees)
        if head is None:
            misses.append(
                f'its {label} {path!r} is outside this checkout ({at!r} against {top!r}){_elsewhere(path, trees)}'
            )
        elif head == os.curdir:
            misses.append(f'its {label} {path!r} is the checkout root, not in {names}')
        elif head in trees:
            return Place(f'its {label} {path!r} is in {head}/', ())
        else:
            misses.append(f'its {label} {path!r} is in this checkout under {head!r}, not in {names}')
    return Place(None, tuple(misses))


def _identity_miss(theirs: Mapping[str, str] | None, mine: Mapping[str, str]) -> str:
    if not names_a_session(mine):
        return f'this session names no native session id ({dict(mine) or "none"}), so ownership cannot be proven'
    if theirs is None:
        return 'its environment cannot be read, so it cannot be proven this session`s'
    return f'its environment names {dict(theirs) or "no session"}, not this session`s {dict(mine)}'


def _ownership(
    pid: int,
    members: set[int],
    *,
    place: Place,
    mine: Session,
    identity_of: Callable[[int], Mapping[str, str] | None],
    holders: Callable[[], Sequence[Holder]],
) -> list[str]:
    """Why the root is no orphan of this checkout: place, identity, a holder that could own it. Empty when it is."""
    reasons = list(place.misses) if place.found is None else []
    ids = mine.as_dict()
    if not same_session(theirs := identity_of(pid), ids):
        reasons.append(_identity_miss(theirs, ids))
    try:
        live = [one for one in holders() if one.pid not in members]
    except (OSError, ValueError, sqlite3.Error) as exc:
        return [*reasons, f'the box ledger or the forge intent journal could not be read: {exc}']
    if blocking := [one for one in live if not another_session(identity_of(one.pid), ids)]:
        named = ', '.join(f'{one.pid} ({one.what})' for one in blocking)
        reasons.append(f'a live holder could own it: {named} -- wait for it to end, or ask the user')
    return reasons


def judge(
    pid: int,
    table: Mapping[int, Proc],
    *,
    orphans: tuple[str, ...],
    born: CreationClock,
    claimed: Callable[[], set[int]],
    place: Place | None,
    mine: Session,
    identity_of: Callable[[int], Mapping[str, str] | None],
    holders: Callable[[], Sequence[Holder]],
) -> Verdict:
    """Judge *pid* as an orphan: every condition is evaluated, so a refusal names each one that failed."""
    members = set(subtree(table, pid, born))
    failed: list[str] = []
    by_place = False
    if not orphan_role(table[pid][1], orphans):
        builtin = ', '.join(repr(sig.pattern) for sig in BUILTIN_ORPHANS)
        role = f'no orphan signature either (built-in {builtin} or {TABLE} orphans)'
        reasons = (
            _ownership(pid, members, place=place, mine=mine, identity_of=identity_of, holders=holders)
            if place is not None
            else []
        )
        by_place = place is not None and not reasons
        if not by_place:
            trees = ', '.join(f'{tree}/' for tree in CWD_TREES)
            failed.append(
                f'{role}; nor is it an orphan of this checkout ({trees}): {"; ".join(reasons)}' if reasons else role
            )
    ppid = table[pid][0]
    if ppid > INIT and ppid in table:  # POSIX reparents an orphan to init: its parent is gone
        parent, child = born(ppid), born(pid)
        if parent is None or child is None or parent <= child:
            failed.append(f'its parent {ppid} is alive ({table[ppid][1][:120]!r}) -- stop that run instead')
    try:
        if held := claimed() & members:
            failed.append(f'{sorted(held)} holds a box claim -- release it through the door that took it')
    except (OSError, sqlite3.Error) as exc:
        failed.append(f'the box ledger could not be read, so a claim cannot be ruled out: {exc}')
    if failed:
        return Verdict(None, tuple(failed))
    said = f'{table[pid][1][:120]!r}'
    if by_place and place is not None:
        return Verdict(
            f'an orphan of this checkout: its parent is gone, {place.found}, its environment names this session, '
            f'no live holder could own it, and it holds no box claim: {said}',
            (),
            by_place=True,
        )
    return Verdict(f'an orphan: its parent is gone and it holds no box claim: {said}', ())


def changed(
    pid: int,
    table: Mapping[int, Proc],
    now: Snapshot,
    *,
    born: CreationClock,
    clock: CreationClock,
    checkout: Path | None,
) -> str | None:
    """Why the judged root is no longer what was judged, re-read right before the first kill; ``None`` when it is."""
    row = now.table.get(pid)
    if row is None or (row[0], row[1]) != (table[pid][0], table[pid][1]) or born(pid) != clock(pid):
        return f'{pid} changed since it was judged (gone, reparented, or its pid reused)'
    if checkout is not None and regenerable_place(checkout, now.cwds.get(pid), now.executables.get(pid)).found is None:
        return f'{pid} left this checkout`s regenerable trees since it was judged'
    return None


def _late_born(
    now: Snapshot, stopped: Mapping[int, int | None], judged: set[int], lines: list[str]
) -> list[tuple[int, int]]:
    """``(child, stopped parent)`` for each process born under a stopped member after the snapshot.

    A member the decision already judged (a skipped, reused pid among them) is never one. One whose birth cannot be
    ordered against that member is reported, never returned; one provably OLDER wears a stale ppid, not this tree.
    """
    found: list[tuple[int, int]] = []
    for late, (parent, *_) in now.table.items():
        if parent not in stopped or late in judged:
            continue
        theirs, mine = stopped[parent], now.stamps.get(late)
        if theirs is None or mine is None:
            lines.append(f'unproven: {late} names stopped {parent} as its parent; their births cannot be ordered')
        elif mine >= theirs:
            found.append((late, parent))
    return found


def stop_root_first(
    pid: int,
    table: Mapping[int, Proc],
    lines: list[str],
    *,
    kill: Callable[[int], None],
    gone: Callable[[int, float], bool],
    born: CreationClock,
    clock: CreationClock,
    refresh: Callable[[], Snapshot],
) -> tuple[int, list[str]]:
    """Stop an orphan ROOT FIRST, then its descendants top-down, then re-census for children born after the snapshot.

    A loop root (``sh mutate2.sh``) stopped last would start its next child while its children are being stopped. A
    process born under a stopped member after the snapshot is stopped too (:func:`_late_born`); a member still alive
    after :data:`KILL_GRACE_S` is reported partial. *clock* answers each creation stamp as the decision saw it.
    """
    stopped: dict[int, int | None] = {}
    alive: list[int] = []

    def stop_one(member: int, command: str, stamp: int | None, note: str = '') -> None:
        if born(member) != stamp:
            lines.append(f'skipped {member}: its pid now names another process (creation stamp moved)')
            return
        lines.append(f'stopped {member}{note}  {command[:120]}')
        kill(member)
        stopped[member] = stamp
        if not gone(member, KILL_GRACE_S):
            alive.append(member)

    judged = subtree(table, pid, clock)
    for member in reversed(judged):
        stop_one(member, table[member][1], clock(member))
    now = refresh()
    for late, parent in _late_born(now, stopped, set(judged), lines):
        for member in (one for one in reversed(subtree(now.table, late, now.stamps.get)) if one not in stopped):
            stop_one(member, now.table[member][1], now.stamps.get(member), f' (born after the snapshot under {parent})')
    if alive := [member for member in alive if born(member) == stopped[member]]:
        return 3, [*lines, f'partial: still alive after {KILL_GRACE_S:g} s: {sorted(alive)}']
    return 0, lines

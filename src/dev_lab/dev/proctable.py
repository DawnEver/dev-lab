"""THE PROCESS TABLE THE STOP DOORS READ: ``{pid: (ppid, command line)}`` and its tree walks.

Split from :mod:`dev_lab.dev.stoprun` (2026-11-15, module-size band): the table, a subtree children
first, the ancestor chain, whose session a pid descends from, and the pids no door may ever stop.
Both the recognized-run door and the approved-controller door (:mod:`dev_lab.dev.stopapproved`) read it.

ONE SNAPSHOT PER DECISION (dev-lab #1128 review): a decision read from three censuses can judge a pid in one and
kill its successor from another. :func:`snapshot` reads the census, pins every creation stamp, and reads the census
again; a pid whose row (parent, command line, cwd, executable) differs between the two reads is :attr:`Snapshot.moved`
and a decision touching it is refused. Windows ppids go stale -- a parent's number can be reused by a younger process
-- so :func:`subtree` given a creation clock never descends into a child provably OLDER than its parent.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

from lab_commons.census import Process, processes

#: A process's creation stamp, ``None`` when unreadable (:data:`lab_commons.liveness.CreationClock`'s shape).
CreationClock = Callable[[int], int | None]

__all__ = [
    'INIT',
    'Proc',
    'Snapshot',
    'ancestors',
    'chain',
    'process_table',
    'snapshot',
    'subtree',
    'unstoppable',
    'whose',
]

#: The pid POSIX reparents an orphan to; a ppid at or below it names no live creator.
INIT: Final = 1

Proc = tuple[int, str]  # (parent pid, command line)


def process_table() -> dict[int, Proc]:
    """``{pid: (ppid, cmdline)}`` for every process, from the one census (:mod:`lab_commons.census`)."""
    return {one.pid: (one.ppid, one.command_line) for one in processes()}


@dataclass(frozen=True)
class Snapshot:
    """One read of the process table a decision is made on: parent and command line, place, and creation stamp."""

    table: dict[int, Proc]
    cwds: dict[int, str | None] = field(default_factory=dict[int, str | None])
    executables: dict[int, str | None] = field(default_factory=dict[int, str | None])
    stamps: dict[int, int | None] = field(default_factory=dict[int, int | None])
    #: The pids whose row differed between the snapshot's two census reads: no decision may rest on them.
    moved: frozenset[int] = frozenset()


def snapshot(born: CreationClock, census: Callable[[], tuple[Process, ...]] = processes) -> Snapshot:
    """Census, every creation stamp, census again: one :class:`Snapshot`, its unstable pids named in ``moved``."""
    first = {one.pid: one for one in census()}
    stamps = {pid: born(pid) for pid in first}
    second = {one.pid: one for one in census()}
    moved = frozenset(pid for pid, one in first.items() if pid in second and _row(second[pid]) != _row(one))
    return Snapshot(
        table={pid: (one.ppid, one.command_line) for pid, one in first.items()},
        cwds={pid: one.cwd or None for pid, one in first.items()},
        executables={pid: one.executable or None for pid, one in first.items()},
        stamps=stamps,
        moved=moved,
    )


def _row(one: Process) -> tuple[int, str, str, str]:
    return one.ppid, one.command_line, one.cwd, one.executable


def subtree(table: Mapping[int, Proc], pid: int, born: CreationClock | None = None) -> list[int]:
    """*pid* and every descendant, deepest first (children are stopped before their parent).

    With *born*, a child provably created BEFORE its parent is skipped: its ppid names a reused number, not this tree.
    """
    order: list[int] = []
    frontier = [pid]
    while frontier:
        current = frontier.pop()
        order.append(current)
        frontier += [
            p for p, (ppid, *_) in table.items()
            if ppid == current and p != current and p not in order and not _older(p, current, born)
        ]  # fmt: skip
    return order[::-1]


def _older(child: int, parent: int, born: CreationClock | None) -> bool:
    """Whether *child* was provably created before *parent* (an unreadable stamp proves nothing)."""
    if born is None:
        return False
    theirs, mine = born(parent), born(child)
    return theirs is not None and mine is not None and mine < theirs


def ancestors(table: Mapping[int, Proc], pid: int) -> set[int]:
    """*pid* and every ancestor the table names (a cycle or an absent parent ends it)."""
    seen: set[int] = set()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid = table[pid][0]
    return seen


def whose(table: Mapping[int, Proc], pid: int, me: int) -> str:
    """Whether *pid* descends from this session: the nearest ancestor it shares with *me* below the tree's root."""
    mine = [*chain(table, me)][:-1]  # the topmost process is everyone's root, never a session
    for ancestor in chain(table, pid):
        if ancestor in mine:
            return f'started from this session (shares ancestor {ancestor}: {table[ancestor][1][:80]!r})'
    return 'not started from this session (no ancestor in common with it)'


def chain(table: Mapping[int, Proc], pid: int) -> list[int]:
    """*pid*, its parent, and so on up the table (cycles and absent parents end it)."""
    seen: list[int] = []
    while pid in table and pid not in seen and pid > INIT:
        seen.append(pid)
        pid = table[pid][0]
    return seen


def unstoppable(pid: int, table: Mapping[int, Proc]) -> str | None:
    """Why *pid* may never be stopped from here whatever it runs -- this process, gone, or an ancestor."""
    if pid in (os.getpid(), os.getppid()):
        return f'{pid} is this process or its parent'
    if pid not in table:
        return f'no process {pid}'
    if pid in ancestors(table, os.getpid()):
        return f'{pid} is an ancestor of this process'
    return None

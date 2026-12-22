"""``python -m dev_lab.dev.hpcaccount allocate`` -- write, show or clear the ONE allocation record.

The record, its reader and the share it sets are :mod:`lab_commons.hpc.allocation` -- a runtime fact every
submitter reads (:func:`lab_commons.hpc.allocation.resolve`, through :func:`dev_lab.dev.forgerecords.read_allocation`).
This is only its WRITER: the verb deciding shares -- and the ONLY cross-borrow between research and verify accounts,
``--borrow research->verify|verify->research`` (user ruling 2026-10-30: none by default) -- the research
accounts each task's pinned requests run on, ``--assign|--unassign <account>=<task>`` (user ruling 2026-12-03, #705;
many-to-many with no required expiry, user ruling 2026-12-20) -- and
the store it lives
in (the forge's records home).
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

import lab_commons.launch as _door
from lab_commons.hpc.allocation import BORROWS, RECORD, Allocation, parse, parse_assigns, parse_shares, render
from lab_commons.hpc.grants import Session
from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['Store', 'allocate', 'allocation_store']


class Store(Protocol):
    """Where the one allocation record lives: read it, replace it, delete it."""

    def read(self) -> str | None:
        """The record's text; ``None`` when there is none."""

    def write(self, text: str) -> None:
        """Replace the record with *text*."""

    def clear(self) -> None:
        """Delete the record."""


class _ForgeStore:
    """:data:`RECORD` on the records home of the checkout's forge, through ``forge records get|put|rm``.

    The forge is reached through its own CLI, launched by the one door, exactly as a person reads the record.
    """

    def _records(self, verb: str, stdin: str | None = None) -> str:
        argv = [sys.executable, '-m', 'dev_lab.dev.forge', 'records', verb, RECORD]
        done = _door.run(argv, input=stdin, capture_output=True, text=True, encoding='utf-8', check=False)
        if done.returncode:
            msg = f'forge records {verb} {RECORD} failed (exit {done.returncode}): {done.stderr.strip()}'
            raise RuntimeError(msg)
        return done.stdout

    def read(self) -> str | None:
        return self._records('get') or None

    def write(self, text: str) -> None:
        self._records('put', text)

    def clear(self) -> None:
        self._records('rm')


def allocation_store() -> Store:
    """The store every submitter reads -- the forge's."""
    return _ForgeStore()


def _parse_until(parser: argparse.ArgumentParser, until: str | None) -> datetime | None:
    """``--until`` as a UTC expiry; ``None`` when it is not given (the allocation holds until cleared)."""
    if until is None:
        return None
    try:
        expires = datetime.fromisoformat(until)
    except ValueError as bad:
        parser.error(str(bad))
    if expires.tzinfo is None:
        parser.error(f'--until {until!r} names no timezone; write it in UTC (...Z)')
    if expires <= datetime.now(UTC):
        parser.error(f'--until {until} is already past')
    return expires


def _in_force(store: Store) -> Allocation | None:
    """The stored record while it is in force; an expired or absent one is ``None`` (nothing of it carries over)."""
    text = store.read()
    if text is None:
        return None
    held = parse(text)
    return held if held.in_force(datetime.now(UTC)) else None


def _accounts(
    parser: argparse.ArgumentParser, held: Mapping[str, frozenset[str]], assign: list[str], unassign: list[str]
) -> dict[str, frozenset[str]]:
    """*held* with every ``--assign`` added and every ``--unassign`` removed; removing what is absent is refused."""
    try:
        added, removed = parse_assigns(assign), parse_assigns(unassign)
    except ValueError as bad:
        parser.error(str(bad))
    accounts = {account: tasks | added.get(account, frozenset()) for account, tasks in held.items()}
    accounts |= {account: tasks for account, tasks in added.items() if account not in accounts}
    for account, tasks in removed.items():
        if absent := tasks - accounts.get(account, frozenset()):
            parser.error(f'--unassign: {account} is not assigned {", ".join(sorted(absent))}; see allocate --show')
        accounts[account] = accounts[account] - tasks
    return {account: tasks for account, tasks in accounts.items() if tasks}


def allocate(argv: list[str]) -> int:
    """``allocate [--until <iso>] [name=cpus/mem_gb ...] [--borrow D] [--assign|--unassign <acct>=<task>] | --show``.

    A write keeps what it does not name of the record in force: its shares unless shares are named, its borrow unless
    ``--borrow`` is, its account assignments plus ``--assign`` less ``--unassign``. Its expiry is ``--until``, or none
    (user ruling 2026-12-20: allocating sets no upper time limit; the record holds until ``--clear``).
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount allocate', description='the one HPC allocation')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--show', action='store_true', help='print the record, or say the share is derived')
    mode.add_argument('--clear', action='store_true', help='delete the record: every share is derived again')
    parser.add_argument(
        '--until', help='optional UTC expiry, ISO 8601 with a zone (2026-10-18T09:00Z); none: until --clear'
    )
    parser.add_argument('shares', nargs='*', help='name=cpus/mem_gb, one per session')
    parser.add_argument(
        '--borrow',
        action='append',
        choices=sorted(BORROWS),
        default=[],
        help='allow this cross-borrow while the record holds (none by default, user ruling 2026-10-30); repeatable',
    )
    parser.add_argument(
        '--assign',
        action='append',
        default=[],
        help='research account=task (bare slug or <slug>@<authority>): add the task to the seat (#705); repeatable',
    )
    parser.add_argument(
        '--unassign', action='append', default=[], help='research account=task: remove the task from the seat'
    )
    args = parser.parse_args(argv)
    store = allocation_store()
    if args.show:
        held = _in_force(store)
        if held is None:
            emit(
                'no allocation in force: every session share is derived from Slurm (max-min over active sessions); '
                'research and verify accounts borrow nothing from each other'
            )
        else:
            emit(render(held))
        return 0
    if args.clear:
        store.clear()
        emit('[allocate] cleared: every session share is derived from Slurm, and nothing is borrowed')
        return 0
    if not args.shares and not args.borrow and not args.assign and not args.unassign:
        parser.error(
            'name at least one share (name=cpus/mem_gb), --borrow direction, --assign or --unassign account=task'
        )
    expires = _parse_until(parser, args.until)
    try:
        shares: dict[str, Session] = parse_shares(args.shares)
    except ValueError as bad:
        parser.error(str(bad))
    held = _in_force(store) or Allocation(None, {})
    accounts = _accounts(parser, held.accounts, args.assign, args.unassign)
    allocation = Allocation(
        expires,
        shares or held.sessions,
        frozenset(args.borrow) if args.borrow else held.borrow,
        accounts,
    )
    text = render(allocation)
    store.write(text)
    emit(text)
    return 0

"""A TASK.md's ``allocations:``: read, added to under the user's ``allocate`` grant, dropped from under ``release``.

An entry is ``<host>:<what>``: which host uses which account or software for the task. hosts-config records what a host
REACHES (:mod:`dev_lab.dev.allocation`); an entry is added only where it does, and dropped whether it does or not.

:func:`allocations_of` is public: a consumer routes a case run by it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from dev_lab.dev import allocation
from dev_lab.dev._task_fields import front
from dev_lab.dev._task_io import TaskRefused, locked
from dev_lab.dev._task_record import land_field, open_record
from dev_lab.dev._task_ruling import consent
from dev_lab.dev.taskledger import ledger

__all__ = ['allocations_of', 'check_allocation', 'check_release', 'release_allocation', 'set_allocation']

_ALLOCATIONS: Final = re.compile(r'(?m)^allocations: (.*)$')


def allocations_of(head: str) -> list[str]:
    """The ``allocations:`` a TASK.md text *head* declares, ``<host>:<what>`` each, in order; ``[]`` when none."""
    found = _ALLOCATIONS.search(head.partition('\n---\n')[0])
    return [one.strip().strip('"') for one in found[1].strip().strip('[]').split(',') if one.strip()] if found else []


def check_allocation(root: Path, slug: str, host: str, what: str, clone: Path | None = None) -> str:
    """The ``<host>:<what>`` entry task *slug* may add; refused when malformed, present, or not reached."""
    if not re.fullmatch(r'[\w.-]+', host) or not re.fullmatch(r'[\w./@-]+', what):
        msg = f'task allocate {slug} names host {host!r} and {what!r}: each is one name (no blank, comma or colon)'
        raise TaskRefused(msg)
    entry = f'{host}:{what}'
    if entry in allocations_of((open_record(root, slug).dir / 'TASK.md').read_text(encoding='utf-8')):
        msg = f'task {slug} already allocates {entry}'
        raise TaskRefused(msg)
    try:
        where = clone or allocation.config_clone()
    except LookupError as unknown:
        raise TaskRefused(str(unknown)) from None
    if refused := allocation.reach_refusal(where, host, what):
        raise TaskRefused(refused)
    return entry


def check_release(root: Path, slug: str, host: str, what: str) -> str:
    """The ``<host>:<what>`` entry task *slug* may drop; refused, naming what it holds, when it holds no such entry.

    hosts-config is not asked: a reach it no longer records is exactly what a release must still drop.
    """
    entry = f'{host}:{what}'
    held = allocations_of((open_record(root, slug).dir / 'TASK.md').read_text(encoding='utf-8'))
    if entry not in held:
        msg = (
            f'task {slug} allocates no {entry} (its allocations: {", ".join(held) or "none"}).\nDoor: release an entry '
            f'it holds, python -m dev_lab.dev.task release {slug} <host> <account|software>'
        )
        raise TaskRefused(msg)
    return entry


def set_allocation(
    slug: str, host: str, what: str, *, clone: Path | None = None, date: str | None = None, dry_run: bool = False,
    authority: str | None = None, ruling: str = '',
) -> str:  # fmt: skip
    """Add ``<host>:<what>`` to task *slug*'s ``allocations:`` under the user's ``allocate`` grant; the journal line.

    Refused before the grant is spent when hosts-config (*clone*, default this machine's) does not record the reach.
    *ruling* (``<task>:D<n>``): the user's journaled ruling that settles it, in place of a grant (toolchain D280).
    """
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        entry = check_allocation(root, slug, host, what, clone)
        settled = consent(root, ruling, slug, host, what, verb='allocate') if ruling else authority

        def rewrite(text: str) -> str:
            return front(text, 'allocations', _field([*allocations_of(text), entry]))

        return land_field(root, found, 'allocate', said=lambda grant: f'allocation: {entry} (authority {grant})',
                          rewrite=rewrite, message=f'chore(tasks): allocate {slug} {entry}', date=date,
                          dry_run=dry_run, authority=settled)  # fmt: skip


def release_allocation(
    slug: str, host: str, what: str, *, date: str | None = None, dry_run: bool = False, authority: str | None = None,
    ruling: str = '',
) -> str:  # fmt: skip
    """Drop ``<host>:<what>`` from task *slug*'s ``allocations:`` under the user's ``release`` grant; the journal line.

    Refused before the grant is spent when the task holds no such entry. *ruling* (``<task>:D<n>``): the user's
    journaled ruling that settles it, in place of a grant (:func:`dev_lab.dev._task_ruling.consent`).
    """
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        entry = check_release(root, slug, host, what)
        settled = consent(root, ruling, slug, host, what, verb='release') if ruling else authority

        def rewrite(text: str) -> str:
            return front(text, 'allocations', _field([e for e in allocations_of(text) if e != entry]))

        return land_field(root, found, 'release',
                          said=lambda grant: f'allocation released: {entry} (authority {grant})', rewrite=rewrite,
                          message=f'chore(tasks): release {slug} {entry}', date=date, dry_run=dry_run,
                          authority=settled)  # fmt: skip


def _field(entries: Sequence[str]) -> str:
    """The TASK.md ``allocations:`` line holding *entries*."""
    return 'allocations: [' + ', '.join(f'"{e}"' for e in entries) + ']'


# ORIGINAL: 2026-12-30, split out of taskbatch; public since a consumer routes its case runs by it (2026-12-31)
__provenance__ = ('original',)

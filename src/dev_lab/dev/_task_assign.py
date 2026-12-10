"""The backlog row verbs; the integrator's ``claim`` re-keys a claimed row (D164), ``assign`` directs an open one.

``assign`` is PROPOSED.

Both move one row of a task's backlog to a known seat -- an open task's ``seat:`` or an open task's slug -- and
both belong to the integrator alone; a non-integrator is refused with its door. :func:`row` dispatches the
``task backlog <verb> B<n>`` row verbs for :mod:`dev_lab.dev.task`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskbacklog
from dev_lab.dev._task_io import TaskRefused, locked
from dev_lab.dev._task_journal import append
from dev_lab.dev.hpcaccount.session import INTEGRATOR, roles

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__provenance__ = ('original',)
__all__ = ['ROW_VERBS', 'VERB_AND_ITEM', 'assign', 'rekey', 'row']

#: The ``task backlog`` verbs that act on one row: ``<verb> B<n>``.
ROW_VERBS: Final = ('done', 'reopen', 'claim', 'assign')
#: A row verb's words: the verb and its item.
VERB_AND_ITEM: Final = 2


def _move(
    root: Path, slug: str, item_id: str, seat: str, *, refused: str, movable: Callable[[taskbacklog.Item], str],
    message: str, dry_run: bool,
) -> tuple[str, taskbacklog.Item]:  # fmt: skip
    """Move *item_id* of *slug*'s backlog to ``claimed:<seat>``; ``(old state, item)``.

    *refused* is the non-integrator's refusal; *movable* names why the found row may not move ('' when it may);
    *message* is the ledger commit's subject, after ``<slug> <id>``.
    """
    if INTEGRATOR not in roles():
        raise TaskRefused(refused)
    with locked(root):
        fields = taskbacklog.open_fields(root)
        known = set(fields) | {s for f in fields.values() if (s := f.get('seat', '').strip())}
        if seat not in known:
            msg = f'{seat!r} is no known seat (an open task seat: or slug): {", ".join(sorted(known)) or "none"}'
            raise TaskRefused(msg)
        queue = taskbacklog.items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        if why := movable(found):
            raise TaskRefused(why)
        item = taskbacklog.Item(found.id, f'claimed:{seat}', found.days, found.source, found.title)
        taskbacklog.write(root, slug, [item if i.id == found.id else i for i in queue],
                           f'chore(tasks): {slug} {item.id} {message}', dry_run=dry_run)  # fmt: skip
    return found.state, item


def rekey(root: Path, slug: str, item_id: str, seat: str, *, dry_run: bool = False) -> tuple[str, taskbacklog.Item]:
    """The integrator re-keys claimed *item_id* of *slug*'s backlog to *seat* (D164); ``(old state, item)``.

    *seat* is a known seat: an open task's ``seat:`` or an open task's slug. *dry_run*: validated, nothing written.
    """
    door = taskbacklog.DOOR
    refused = (
        f'backlog claim belongs to the integrator alone and this session does not hold the {INTEGRATOR} '
        f'role (a consent credential: python -m dev_lab.dev.hpcaccount.session status); a seat takes its own work '
        f'with {door} --seat <seat>'
    )

    def movable(found: taskbacklog.Item) -> str:
        if found.state.startswith('claimed:'):
            return ''
        return f'{found.id} is {found.state}, not claimed; an open row is taken with {door} --seat {seat}'

    return _move(root, slug, item_id, seat, refused=refused, movable=movable, message=f'claimed by {seat} (D164)',
                 dry_run=dry_run)  # fmt: skip


def assign(root: Path, slug: str, item_id: str, seat: str, *, dry_run: bool = False) -> taskbacklog.Item:
    """PROPOSED: the integrator directs OPEN *item_id* of *slug*'s backlog to *seat*; the item, now ``claimed:<seat>``.

    The seat's next unscoped ``task next`` serves it first (an unfinished claim leads, :func:`taskbacklog.claim`); the
    journal records who assigned it. A non-integrator is refused with the door: ask the integrator. *dry_run*:
    validated, nothing written or journaled.
    """
    refused = (
        f'backlog assign belongs to the integrator alone and this session does not hold the {INTEGRATOR} '
        'role (a consent credential: python -m dev_lab.dev.hpcaccount.session status).\n'
        f'Door: ask the integrator to assign {item_id} to {seat}; a seat takes its own work with {taskbacklog.DOOR}'
    )
    _, item = _move(root, slug, item_id, seat, refused=refused, dry_run=dry_run, message=f'assigned to {seat}',
                    movable=lambda found: '' if found.state == 'open' else (
                        f'{found.id} is {found.state}, not open; a claimed row moves with task backlog claim '
                        f'{found.id} --seat {seat} --task {slug}'))  # fmt: skip
    if not dry_run:
        session = taskbacklog.session() or 'unknown'
        append(slug, 'log', f'{item.id} assigned to seat {seat} by the integrator (session {session})')
    return item


def row(root: Path, slug: str, words: Sequence[str], *, seat: str, reason: str, dry_run: bool) -> str:
    """What one backlog row verb (*words*: ``<verb> B<n>``, :data:`ROW_VERBS`) did; '' when *words* is none.

    ``claim`` and ``assign`` without a *seat* are none: the caller's usage refusal answers them.
    """
    if len(words) != VERB_AND_ITEM or words[0] not in ROW_VERBS:
        return ''
    verb, ref = words
    if verb == 'done':
        return f'[task] {slug} backlog: {taskbacklog.done(root, slug, ref, dry_run=dry_run).line}'
    if verb == 'reopen':
        return f'[task] {slug} backlog: {taskbacklog.reopen(root, slug, ref, reason=reason, dry_run=dry_run).line}'
    if not seat:
        return ''
    if verb == 'assign':
        return f'{slug} {ref.upper()} open -> {assign(root, slug, ref, seat, dry_run=dry_run).state}'
    old, item = rekey(root, slug, ref, seat, dry_run=dry_run)
    return f'{slug} {item.id} {old} -> {item.state}'

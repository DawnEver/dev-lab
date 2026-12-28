"""The backlog row verbs; the integrator re-keys (D164), assigns or moves (to another task) one row.

``assign`` and ``move`` are PROPOSED; :func:`move` states its semantics.

Both move one row of a task's backlog to a known seat -- an open task's ``seat:`` or an open task's slug -- and
both belong to the integrator alone; a non-integrator is refused with its door. :func:`row` dispatches the
``task backlog <verb> B<n>`` row verbs for :mod:`dev_lab.dev.task`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev import licenseclaim, taskbacklog
from dev_lab.dev._task_io import TaskRefused, locked
from dev_lab.dev._task_journal import append
from dev_lab.dev.hpcaccount.session import INTEGRATOR, roles

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__provenance__ = ('original',)
__all__ = ['ROW_VERBS', 'VERB_AND_ITEM', 'assign', 'move', 'rekey', 'reopen', 'retitle', 'row']

#: The ``task backlog`` verbs that act on one row: ``<verb> B<n>``.
ROW_VERBS: Final = ('done', 'reopen', 'retitle', 'claim', 'assign', 'move')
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


def reopen(root: Path, slug: str, item_id: str, *, reason: str, dry_run: bool = False) -> taskbacklog.Item:
    """PROPOSED: restore done *item_id* of *slug*'s backlog to open and journal *reason*; the item.

    *dry_run*: validated, nothing written or journaled.
    """
    reason = ' '.join(reason.split())
    if not reason:
        msg = f'reopening {item_id} needs its cause: task backlog reopen {item_id} --reason "<why>"'
        raise TaskRefused(msg)
    with locked(root):
        queue = taskbacklog.items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        if found.state != 'done':
            msg = f'{found.id} is {found.state}, not done; only a done item reopens'
            raise TaskRefused(msg)
        item = taskbacklog.Item(found.id, 'open', found.days, found.source, found.title)
        taskbacklog.write(root, slug, [item if i.id == found.id else i for i in queue],
                          f'chore(tasks): {slug} reopen {item.id}', dry_run=dry_run)  # fmt: skip
    if dry_run:
        return item
    append(slug, 'log', f'{item.id} reopened: {reason}')
    return item


def retitle(root: Path, slug: str, item_id: str, title: str, *, reason: str, dry_run: bool = False) -> taskbacklog.Item:
    """PROPOSED: correct the title of unfinished *item_id* of *slug*'s backlog and journal *reason*; the item.

    A correction in the journal alone leaves the row to be served wrong again. The new title ends the item's
    deferrals (:func:`taskbacklog.deferrals`). *dry_run*: validated, nothing written or journaled.
    """
    reason, title = ' '.join(reason.split()), ' '.join(title.split())
    if not reason or not title:
        msg = (
            f'retitling {item_id} needs its title and cause: task backlog retitle {item_id} "<title>" --reason "<why>"'
        )
        raise TaskRefused(msg)
    licenseclaim.refuse(title, 'the title')
    with locked(root):
        queue = taskbacklog.items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        if found.state == 'done':
            msg = f'{found.id} is done; only an unfinished item is retitled (task backlog reopen first)'
            raise TaskRefused(msg)
        item = taskbacklog.Item(found.id, found.state, found.days, found.source, title)
        taskbacklog.write(root, slug, [item if i.id == found.id else i for i in queue],
                          f'chore(tasks): {slug} retitle {item.id}', dry_run=dry_run)  # fmt: skip
    if dry_run:
        return item
    append(slug, 'log', f'{item.id} retitled: {reason}')
    return item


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


def move(root: Path, src: str, item_id: str, dst: str, *, dry_run: bool = False) -> tuple[str, taskbacklog.Item]:
    """PROPOSED: the integrator moves open or claimed *item_id* of *src*'s backlog to open task *dst*.

    The row opens on *dst* (its estimate, source and title, cited ``(moved from <src>#B<n>)``; its *src* journal
    lines are carried to *dst*'s journal) and closes on *src* as ``done`` cited ``(moved to <dst>#B<m>)`` -- done
    keeps ``task backlog``, ``task next`` and ``--check`` correct with no new state. *dst* is written first, then
    *src*: a crash between leaves the row on *dst* and still open on *src*, and the retry finds the carried cite on
    *dst* and only closes *src*. ``(old src line, the dst item)``; *dry_run*: validated, nothing written.
    """
    if INTEGRATOR not in roles():
        msg = (
            f'backlog move belongs to the integrator alone and this session does not hold the {INTEGRATOR} '
            'role (a consent credential: python -m dev_lab.dev.hpcaccount.session status).\n'
            f'Door: ask the integrator to move {item_id} of {src} to {dst}'
        )
        raise TaskRefused(msg)
    if src == dst:
        msg = f'{item_id} already sits on {src}; move it with --to <another open task>'
        raise TaskRefused(msg)
    with locked(root):
        if dst not in (known := taskbacklog.open_fields(root)):
            msg = f'{dst!r} is no open task: {", ".join(sorted(known)) or "none"}; task list names them'
            raise TaskRefused(msg)
        queue = taskbacklog.items(root, src)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {src} backlog; task backlog --task {src} lists it'
            raise TaskRefused(msg)
        if found.state == 'done':
            msg = f'{found.id} of {src} is done; only an open or claimed row moves (task backlog reopen first)'
            raise TaskRefused(msg)
        cite = f'(moved from {src}#{found.id})'
        theirs = taskbacklog.items(root, dst)
        carried = next((i for i in theirs if i.title.endswith(cite)), None)
        item = carried or taskbacklog.Item(f'B{max((int(i.id[1:]) for i in theirs), default=0) + 1}', 'open',
                                           found.days, found.source, f'{found.title} {cite}')  # fmt: skip
        if carried is None:
            taskbacklog.write(root, dst, [*theirs, item], f'chore(tasks): {dst} {item.id} moved from {src} {found.id}',
                              dry_run=dry_run)  # fmt: skip
        gone = f'{found.title} (moved to {dst}#{item.id})'
        closed = taskbacklog.Item(found.id, 'done', found.days, found.source, gone)
        taskbacklog.write(root, src, [closed if i.id == found.id else i for i in queue],
                          f'chore(tasks): {src} {found.id} moved to {dst} {item.id}', dry_run=dry_run)  # fmt: skip
    if not dry_run:
        _journal(root, src, found, dst, item, fresh=carried is None)
    return found.line, item


def _journal(root: Path, src: str, found: taskbacklog.Item, dst: str, item: taskbacklog.Item, *, fresh: bool) -> None:
    """Journal a move on both tasks; *fresh* (not a retry) carries *found*'s *src* journal lines to *dst*."""
    session = taskbacklog.session() or 'unknown'
    append(src, 'log', f'{found.id} moved to {dst}#{item.id} by the integrator (session {session})')
    if not fresh:
        return
    journal = root / src / 'JOURNAL.md'
    mention = re.compile(rf'\b{found.id}\b')
    lines = journal.read_text(encoding='utf-8').splitlines() if journal.is_file() else []
    history = [ln.removeprefix('- ') for ln in lines if mention.search(ln)]
    carried = f'; carried from {src}: ' + ' | '.join(history) if history else ''
    append(dst, 'log', f'{item.id} moved from {src}#{found.id} ({found.line}) by the integrator '
                       f'(session {session}){carried}')  # fmt: skip


def _moved(root: Path, slug: str, ref: str, to: str, *, dry_run: bool) -> str:
    """What ``move`` did; '' without *to*."""
    if not to:
        return ''
    old, item = move(root, slug, ref, to, dry_run=dry_run)
    return f'{slug} {old} -> {to}: {item.line}'


def row(root: Path, slug: str, words: Sequence[str], *, seat: str, reason: str, dry_run: bool, to: str = '') -> str:
    """What one backlog row verb (*words*: ``<verb> B<n>``, :data:`ROW_VERBS`) did; '' when *words* is none.

    ``claim`` and ``assign`` without a *seat*, and ``move`` without *to*, are none: the caller's usage refusal
    answers them.
    """
    title = ' '.join(words[VERB_AND_ITEM:])
    if len(words) < VERB_AND_ITEM or words[0] not in ROW_VERBS or bool(title) != (words[0] == 'retitle'):
        return ''
    verb, ref = words[:VERB_AND_ITEM]
    if verb == 'move':
        return _moved(root, slug, ref, to, dry_run=dry_run)
    if verb in {'done', 'reopen', 'retitle'}:
        if verb == 'done':
            item = taskbacklog.done(root, slug, ref, dry_run=dry_run)
        elif verb == 'reopen':
            item = reopen(root, slug, ref, reason=reason, dry_run=dry_run)
        else:
            item = retitle(root, slug, ref, title, reason=reason, dry_run=dry_run)
        return f'[task] {slug} backlog: {item.line}'
    if not seat:
        return ''
    if verb == 'assign':
        return f'{slug} {ref.upper()} open -> {assign(root, slug, ref, seat, dry_run=dry_run).state}'
    old, item = rekey(root, slug, ref, seat, dry_run=dry_run)
    return f'{slug} {item.id} {old} -> {item.state}'

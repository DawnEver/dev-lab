"""THE WORK QUEUE (PROPOSED, D267/D384): a task's ordered backlog, so no session on the task sits idle.

A task's backlog is ``<ledger>/<slug>/BACKLOG.md``, written only through the task door
(LEDGER-WRITES-THROUGH-ITS-DOOR), one item per line, in order::

    - B<n> <state> <estimate>d <source> -- <title>

*state* is ``open``, ``claimed:<session>`` or ``done``; *source* is the issue (``#12``) or ruling (``D4``) the item
answers; *estimate* is in working days. The doors:

* ``task backlog add "<title>" --source <ref> --estimate <n>d`` -- append an item (:func:`add`);
* ``task next`` -- the session's unfinished claim, else the first open item, claimed by this session (:func:`claim`);
* ``task backlog done B<n>`` -- retire an item (:func:`done`); ``task backlog`` lists the queue;
* ``task backlog reopen B<n> --reason "<why>"`` (PROPOSED) -- the way back from done: the item is open again and
  the task's journal logs why (:func:`reopen`). An item names no head (lane or PR) -- ``claimed:<session>`` is a
  session, *source* an issue or ruling -- so ``done`` cannot yet ask for a head's forge verdict;
* ``task backlog --check`` -- every open task whose unfinished work is under a week (:data:`WEEK_DAYS`), so the
  integrator refills it (:func:`check`);
* the Stop hook ``python -m dev_lab.dev.taskbacklog stop`` -- a main session whose branch's task still holds an open
  item is held ONCE per turn (``stop_hook_active`` lets the next stop through), naming the item and ``task next``.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.log import emit

from dev_lab.dev import native_session, taskledger
from dev_lab.dev._task_io import TaskRefused, commit, locked

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    'DOOR',
    'FILE',
    'WEEK_DAYS',
    'Item',
    'add',
    'check',
    'claim',
    'done',
    'items',
    'listed',
    'main',
    'reopen',
    'session',
    'stop_check',
]

#: The backlog file in a task's directory.
FILE: Final = 'BACKLOG.md'
#: A week of work, in working days: a task whose unfinished estimate is below it needs refilling.
WEEK_DAYS: Final = 5.0
#: The door a held session takes.
DOOR: Final = 'python -m dev_lab.dev.task next'
_LINE: Final = re.compile(r'^- (B\d+) (open|done|claimed:\S+) (\d+(?:\.\d+)?)d (\S+) -- (.+)$')
_ESTIMATE: Final = re.compile(r'^(\d+(?:\.\d+)?)\s*d$')


@dataclass(frozen=True)
class Item:
    """One backlog item."""

    id: str
    state: str
    days: float
    source: str
    title: str

    @property
    def line(self) -> str:
        """The item as its ``BACKLOG.md`` line."""
        return f'- {self.id} {self.state} {self.days:g}d {self.source} -- {self.title}'


def items(root: Path, slug: str) -> list[Item]:
    """The backlog of task *slug* in the ledger *root*, in order; ``[]`` when it has none."""
    path = root / slug / FILE
    if not path.is_file():
        return []
    found: list[Item] = []
    for n, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not text.strip():
            continue
        if not (m := _LINE.match(text)):
            msg = f'{path.as_posix()}:{n} is no backlog line ({text!r}); fix it with task backlog, never by hand'
            raise TaskRefused(msg)
        found.append(Item(m[1], m[2], float(m[3]), m[4], m[5]))
    return found


def _write(root: Path, slug: str, queue: list[Item], message: str, *, dry_run: bool) -> None:
    if dry_run:
        return
    (root / slug / FILE).write_text(''.join(i.line + '\n' for i in queue), encoding='utf-8', newline='\n')
    commit(root, message, f'{slug}/{FILE}')


def _open_task(root: Path, slug: str) -> None:
    try:
        taskledger.task_in(root, slug)
    except ValueError as gone:
        msg = f'no open task {slug}: {gone}'
        raise TaskRefused(msg) from None


def add(root: Path, slug: str, title: str, *, source: str, estimate: str, dry_run: bool = False) -> Item:
    """Append an open item to *slug*'s backlog; the item (*dry_run*: validated and numbered, nothing written)."""
    if not (m := _ESTIMATE.match(estimate.strip())) or float(m[1]) <= 0:
        msg = f'estimate {estimate!r} is not working days; pass --estimate <n>d (e.g. 1.5d)'
        raise TaskRefused(msg)
    if not re.fullmatch(r'\S+', source):
        msg = 'an item needs its source: --source <#issue|D<n>> (one word)'
        raise TaskRefused(msg)
    title = ' '.join(title.split())
    if not title:
        msg = 'an item needs a title: task backlog add "<title>" --source <ref> --estimate <n>d'
        raise TaskRefused(msg)
    _open_task(root, slug)
    with locked(root):
        queue = items(root, slug)
        n = max((int(i.id[1:]) for i in queue), default=0) + 1
        item = Item(f'B{n}', 'open', float(m[1]), source, title)
        _write(root, slug, [*queue, item], f'chore(tasks): {slug} backlog add B{n}', dry_run=dry_run)
    return item


def claim(root: Path, slug: str, session: str, *, dry_run: bool = False) -> Item:
    """*session*'s unfinished claim on *slug*, else the first open item, now claimed by *session* (*dry_run*: not)."""
    if not session:
        msg = 'no session to claim for; run inside a harness (CLAUDE_CODE_SESSION_ID)'
        raise TaskRefused(msg)
    with locked(root):
        queue = items(root, slug)
        mine = f'claimed:{session}'
        if held := next((i for i in queue if i.state == mine), None):
            return held
        free = next((i for i in queue if i.state == 'open'), None)
        if free is None:
            msg = (
                f'the {slug} backlog holds no open item.\n'
                f'Door: the integrator adds one: python -m dev_lab.dev.task backlog add "<title>" '
                f'--source <#issue|D<n>> --estimate <n>d'
            )
            raise TaskRefused(msg)
        item = Item(free.id, mine, free.days, free.source, free.title)
        _write(root, slug, [item if i.id == free.id else i for i in queue], f'chore(tasks): {slug} claim {item.id}',
               dry_run=dry_run)  # fmt: skip
    return item


def done(root: Path, slug: str, item_id: str, *, dry_run: bool = False) -> Item:
    """Mark *item_id* of *slug*'s backlog done; the item (*dry_run*: validated, nothing written)."""
    with locked(root):
        queue = items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        item = Item(found.id, 'done', found.days, found.source, found.title)
        _write(root, slug, [item if i.id == found.id else i for i in queue], f'chore(tasks): {slug} done {item.id}',
               dry_run=dry_run)  # fmt: skip
    return item


def reopen(root: Path, slug: str, item_id: str, *, reason: str, dry_run: bool = False) -> Item:
    """PROPOSED: restore done *item_id* of *slug*'s backlog to open and journal *reason*; the item.

    *dry_run*: validated, nothing written or journaled.
    """
    reason = ' '.join(reason.split())
    if not reason:
        msg = f'reopening {item_id} needs its cause: task backlog reopen {item_id} --reason "<why>"'
        raise TaskRefused(msg)
    with locked(root):
        queue = items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        if found.state != 'done':
            msg = f'{found.id} is {found.state}, not done; only a done item reopens'
            raise TaskRefused(msg)
        item = Item(found.id, 'open', found.days, found.source, found.title)
        _write(root, slug, [item if i.id == found.id else i for i in queue], f'chore(tasks): {slug} reopen {item.id}',
               dry_run=dry_run)  # fmt: skip
    if dry_run:
        return item
    from dev_lab.dev._task_journal import append  # noqa: PLC0415 -- the journal door imports the ledger graph

    append(slug, 'log', f'{item.id} reopened: {reason}')
    return item


def listed(root: Path, slug: str) -> str:
    """*slug*'s backlog, one line per item, or the add door when it is empty."""
    queue = items(root, slug)
    return '\n'.join(i.line for i in queue) or f'[task] the {slug} backlog is empty; add: task backlog add ...'


def check(root: Path) -> str:
    """Every open task whose unfinished estimate is under :data:`WEEK_DAYS`; ``''`` when every task holds a week."""
    short: list[str] = []
    for head in sorted(root.glob('*/TASK.md')):
        slug = head.parent.name
        try:
            taskledger.task_in(root, slug)
        except ValueError:
            continue
        days = sum(i.days for i in items(root, slug) if i.state != 'done')
        if days < WEEK_DAYS:
            short.append(f'  {slug}: {days:g} d of {WEEK_DAYS:g} d')
    if not short:
        return ''
    return '\n'.join(
        [f'[task] backlog under a week ({len(short)}); refill with task backlog add --task <slug>:', *short]
    )


def stop_check(payload: Mapping[str, object]) -> str | None:
    """The Stop hook's reason: the branch's task still holds an open item; ``None`` otherwise, and once per turn."""
    if payload.get('stop_hook_active'):
        return None
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    try:
        slug = taskledger.slug_on(taskledger.branch_of(cwd))
        root = taskledger.ledger()
        queue = items(root, slug) if slug else []
    except LookupError, ValueError, OSError:
        return None
    free = next((i for i in queue if i.state == 'open'), None)
    if free is None:
        return None
    return f'work remains: {free.id} {free.title} ({free.source}, {free.days:g} d); door: {DOOR}'


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``stop``: the Stop hook -- hold a session whose task still holds unclaimed work, once per turn."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] != ['stop']:
        emit(f'[task] taskbacklog takes stop, not {args!r}', err=True)
        return 2
    try:
        found: object = json.load(stdin or sys.stdin)
    except ValueError:
        found = {}
    payload = cast('dict[str, object]', found) if isinstance(found, dict) else {}
    if reason := stop_check(payload):
        emit(json.dumps({'decision': 'block', 'reason': reason}))
    return 0


def session() -> str:
    """The running harness session's native id, or ``''`` outside one."""
    running = native_session.current()
    return native_session.split(running)[1] if running else ''


if __name__ == '__main__':
    sys.exit(main())


__provenance__ = ('original',)

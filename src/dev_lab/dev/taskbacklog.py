"""THE WORK QUEUE (PROPOSED, D267/D384): a task's ordered backlog, so no session on the task sits idle.

A task's backlog is ``<ledger>/<slug>/BACKLOG.md``, written only through the task door
(LEDGER-WRITES-THROUGH-ITS-DOOR), one item per line, in order::

    - B<n> <state> <estimate>d <source> -- <title>

*state* is ``open``, ``claimed:<session>`` or ``done``; *source* is the issue (``#12``) or ruling (``D4``) the item
answers; *estimate* is in working days. The doors:

* ``task backlog add "<title>" --source <ref> --estimate <n>d`` -- append an item (:func:`add`);
* ``task next`` -- the session's unfinished claim, else the first open item, claimed by this session (:func:`claim`);
* ``task next --defer B<n> [--reason "<why>"]`` (PROPOSED, c164023) -- this session cannot take B<n>: a claim it
  holds on it is released, the journal records ``B<n> deferred by session <id> [item <digest>]: <why>`` and the next
  open item is handed out. DEFER-LIVES-WHILE-ITEM-UNCHANGED: a deferral binds only the deferring session and lives
  while the item is unchanged -- its estimate, source and title (the ``[item <digest>]``) as deferred and no later
  ``B<n> reopened`` line; an edited or reopened item is offered again (:func:`deferrals`). ``task backlog`` shows
  each live deferral on its item's line;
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

import hashlib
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
    from collections.abc import Callable, Mapping

__all__ = [
    'DOOR',
    'FILE',
    'WEEK_DAYS',
    'Deferral',
    'Item',
    'add',
    'check',
    'claim',
    'deferrals',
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
#: A deferral's journal line (written by :func:`claim`) and a reopen's, which ends every deferral of its item.
_DEFERRED: Final = re.compile(r'^- \S+ progress: (B\d+) deferred by session (\S+) \[item ([0-9a-f]{8})\](?:: (.*))?$')
_REOPENED: Final = re.compile(r'^- \S+ progress: (B\d+) reopened: ')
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

    @property
    def digest(self) -> str:
        """What a deferral binds to: the item's estimate, source and title, never its state."""
        return hashlib.sha256(f'{self.days:g} {self.source} -- {self.title}'.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Deferral:
    """One live deferral: *session* cannot take item *id*, for *reason*."""

    id: str
    session: str
    reason: str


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


def deferrals(root: Path, slug: str, queue: list[Item] | None = None) -> list[Deferral]:
    """The live deferrals of *slug*'s backlog under DEFER-LIVES-WHILE-ITEM-UNCHANGED, oldest first."""
    journal = root / slug / 'JOURNAL.md'
    if not journal.is_file():
        return []
    current = {i.id: i for i in (items(root, slug) if queue is None else queue)}
    live: dict[tuple[str, str], Deferral] = {}
    for line in journal.read_text(encoding='utf-8').splitlines():
        if m := _REOPENED.match(line):
            live = {k: d for k, d in live.items() if d.id != m[1]}
        elif (m := _DEFERRED.match(line)) and (item := current.get(m[1])) and item.digest == m[3]:
            live[m[1], m[2]] = Deferral(m[1], m[2], m[4] or '')
    return [d for d in live.values() if current[d.id].state != 'done']


def _deferred_line(d: Deferral) -> str:
    return f'{d.id} deferred by {d.session}' + (f': {d.reason}' if d.reason else '')


def claim(
    root: Path,
    slug: str,
    session: str,
    *,
    defer: tuple[str, ...] = (),
    reason: str = '',
    dry_run: bool = False,
    skip: Callable[[Item], bool] | None = None,
    skipped: str = '',
) -> Item:
    """*session*'s unfinished claim on *slug*, else the first open item, now claimed by *session* (*dry_run*: not).

    *defer* names items *session* cannot take, journaled with *reason*: a claim on one is released and it is skipped
    while its deferral lives (:func:`deferrals`).
    An open item *skip* passes over is never claimed; when every open item is skipped so, the refusal lists them and
    ends with *skipped*, the caller's cause and door.
    """
    if not session:
        msg = 'no session to claim for; run inside a harness (CLAUDE_CODE_SESSION_ID)'
        raise TaskRefused(msg)
    reason = ' '.join(reason.split())
    mine = f'claimed:{session}'
    with locked(root):
        queue = items(root, slug)
        named = {i.id: i for i in queue}
        wanted = tuple(dict.fromkeys(d.upper() for d in defer))
        if unknown := [d for d in wanted if d not in named or named[d].state == 'done']:
            msg = f'cannot defer {", ".join(unknown)}: no unfinished item of the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        queue = [Item(i.id, 'open', i.days, i.source, i.title) if i.id in wanted and i.state == mine else i
                 for i in queue]  # fmt: skip
        new = [Deferral(d, session, reason) for d in wanted]
        deferred = {d.id for d in [*deferrals(root, slug, queue), *new] if d.session == session}
        held = next((i for i in queue if i.state == mine), None)
        takeable = [i for i in queue if i.state == 'open' and i.id not in deferred]
        free = held or next((i for i in takeable if skip is None or not skip(i)), None)
        if free is None and takeable:
            msg = f'every open item of the {slug} backlog is skipped here ({", ".join(i.id for i in takeable)}): '
            raise TaskRefused(msg + skipped)
        if free is None:
            mine_now = [d for d in [*deferrals(root, slug, queue), *new] if d.session == session]
            listed_ = ''.join(f'\n  {_deferred_line(d)}' for d in mine_now)
            msg = (
                f'the {slug} backlog holds no open item this session can take.{listed_}\n'
                f'Door: the integrator adds one: python -m dev_lab.dev.task backlog add "<title>" '
                f'--source <#issue|D<n>> --estimate <n>d'
            )
            raise TaskRefused(msg)
        item = free if held else Item(free.id, mine, free.days, free.source, free.title)
        if not held or wanted:
            label = f'claim {item.id}' + (f', defer {" ".join(wanted)}' if wanted else '')
            _write(root, slug, [item if i.id == item.id else i for i in queue], f'chore(tasks): {slug} {label}',
                   dry_run=dry_run)  # fmt: skip
    if wanted and not dry_run:
        from dev_lab.dev._task_journal import append  # noqa: PLC0415 -- the journal door imports the ledger graph

        for d in wanted:
            append(slug, 'log', f'{d} deferred by session {session} [item {named[d].digest}]' +
                   (f': {reason}' if reason else ''))  # fmt: skip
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
    later: dict[str, list[str]] = {}
    for d in deferrals(root, slug, queue):
        later.setdefault(d.id, []).append(_deferred_line(d).removeprefix(f'{d.id} '))
    return (
        '\n'.join(i.line + (f' ({"; ".join(later[i.id])})' if i.id in later else '') for i in queue)
        or f'[task] the {slug} backlog is empty; add: task backlog add ...'
    )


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

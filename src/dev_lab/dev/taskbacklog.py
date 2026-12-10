"""THE WORK QUEUE (PROPOSED, D267/D384): a task's ordered backlog, so no session on the task sits idle.

A task's backlog is ``<ledger>/<slug>/BACKLOG.md``, written only through the task door
(LEDGER-WRITES-THROUGH-ITS-DOOR), one item per line, in order::

    - B<n> <state> <estimate>d <source> -- <title>

*state* is ``open``, ``claimed:<holder>`` or ``done``; the holder is the claiming seat, else (a task naming no
``seat:``) the task's slug -- never a session (D164: sessions are routinely replaced, so a new session of the seat
continues its claims with no release step); *source* is the issue (``#12``) or ruling (``D4``) the item
answers; *estimate* is in working days. The doors:

* ``task backlog add "<title>" --source <ref> --estimate <n>d`` -- append an item (:func:`add`);
* ``task next`` -- the seat's unfinished claim (whichever of its sessions claimed it), else the first open
  item, else the first open journal item
  ``O<n>`` of the tasks sharing this task's ``seat:``, else the first open row of the checkout's integration
  ``migration/maps/*.toml`` whose ``owner`` is one of those tasks or under their ``modules:`` (:func:`map_rows`),
  claimed for this seat (:func:`claim`); before it serves or lists, the ledger is fetched
  (:func:`dev_lab.dev.taskpublish.refresh`) and a copy it cannot make fresh is named with how far behind it is;
* ``task next --defer B<n> [--reason "<why>"]`` (PROPOSED, c164023) -- this session cannot take B<n>: a claim it
  holds on it is released, the journal records ``B<n> deferred by session <id> [item <digest>]: <why>`` and the next
  open item is handed out. DEFER-LIVES-WHILE-ITEM-UNCHANGED: a deferral binds only the deferring session and lives
  while the item is unchanged -- its estimate, source and title (the ``[item <digest>]``) as deferred and no later
  ``B<n> reopened`` line; an edited or reopened item is offered again (:func:`deferrals`). ``task backlog`` shows
  each live deferral on its item's line;
* ``task backlog --migrate-claims [--dry-run]`` -- the one-shot move of rows still claimed by a SESSION (before
  D164) to the seat that session claimed for: the seat of the task holding its rows; a session whose rows sit
  under several seats is left and named (:func:`migrate_claims`);
* ``task next --task X`` -- only X: its claims, then its backlog, journal items and rows in its own order; X holding
  none is refused naming the seat-wide ``task next`` and ``task backlog --task X``;
* ``task backlog assign B<n> --seat <S>`` (PROPOSED) -- the integrator directs an OPEN item to seat S: it becomes
  ``claimed:S``, so S's next ``task next`` serves it first, and the journal records who assigned it (:func:`assign`);
* ``task backlog done B<n>`` -- retire an item (:func:`done`); ``task backlog`` lists the queue;
* ``task backlog reopen B<n> --reason "<why>"`` (PROPOSED) -- the way back from done: the item is open again and
  the task's journal logs why (:func:`reopen`). An item names no head (lane or PR) -- ``claimed:<holder>`` is a
  seat, *source* an issue or ruling -- so ``done`` cannot yet ask for a head's forge verdict;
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
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.log import emit

from dev_lab.dev import native_session, taskjournal, taskledger, taskmodules, taskpublish
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev.checkout import git_out
from dev_lab.dev.hpcaccount.session import INTEGRATOR, roles

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = [
    'DOOR',
    'FILE',
    'MAPS_DIR',
    'WEEK_DAYS',
    'Deferral',
    'Item',
    'Row',
    'Served',
    'add',
    'assign',
    'assigned_seat',
    'check',
    'claim',
    'deferrals',
    'done',
    'items',
    'listed',
    'main',
    'map_rows',
    'migrate_claims',
    'rekey',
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
    if stale := taskpublish.refresh(root):  # number from origin's queue; publish renumbers what still races
        emit(stale, err=True)
    with locked(root):
        queue = items(root, slug)
        n = max((int(i.id[1:]) for i in queue), default=0) + 1
        item = Item(f'B{n}', 'open', float(m[1]), source, title)
        _write(root, slug, [*queue, item], f'chore(tasks): {slug} backlog add B{n}', dry_run=dry_run)
    return item


def _open_fields(root: Path) -> dict[str, dict[str, str]]:
    """Each open task's frontmatter, by slug."""
    found: dict[str, dict[str, str]] = {}
    for head in sorted(root.glob('*/TASK.md')):
        try:
            taskledger.task_in(root, head.parent.name)
            found[head.parent.name] = taskjournal.frontmatter(head.read_text(encoding='utf-8'))
        except ValueError, OSError:
            continue
    return found


def _open_items(root: Path, slug: str) -> list[taskjournal.Item]:
    """*slug*'s open journal items ``O<n>`` not yet taken into its backlog, in the journal's order."""
    path = root / slug / 'JOURNAL.md'
    if not path.is_file():
        return []
    taken = {i.source for i in items(root, slug)}
    return [o for o in taskjournal.scan(path.read_text(encoding='utf-8')).items if o.open and f'O{o.n}' not in taken]


@dataclass(frozen=True)
class Row:
    """One open row of a locked map: its id, its ``owner`` (a module path, or a task slug) and its capability."""

    id: str
    owner: str
    title: str


#: The directory of locked maps (:mod:`dev_lab.dev.famtests.moduleowners`) in a consumer's tree.
MAPS_DIR: Final = 'migration/maps'


def map_rows(checkout: Path) -> list[Row]:
    """Every ``status = "open"`` row with an ``id`` and ``owner`` in *checkout*'s integration maps, in file order.

    Read at the remote tip of the registered integration branch (:func:`~dev_lab.dev.mainsync.tracking`), never the
    checkout's possibly stale branch; a checkout registering none has no maps to serve.
    """
    # mainsync pulls the forge and box stacks; this module sits on the hook path (test_dev_hook_budget).
    from dev_lab.dev.mainsync import tracking  # noqa: PLC0415

    try:
        ref = tracking(checkout)
    except ValueError:
        return []
    listed = git_out(checkout, 'ls-tree', '--name-only', f'{ref}:{MAPS_DIR}')
    rows: list[Row] = []
    for name in sorted((listed or '').split()):
        if not name.endswith('.toml') or (text := git_out(checkout, 'show', f'{ref}:{MAPS_DIR}/{name}')) is None:
            continue
        try:
            doc = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            continue
        for table in doc.values():
            for row in cast('list[object]', table) if isinstance(table, list) else []:
                if not isinstance(row, dict):
                    continue
                cells = cast('dict[str, object]', row)
                if cells.get('status') == 'open' and cells.get('id') and cells.get('owner'):
                    rows.append(Row(str(cells['id']), str(cells['owner']), str(cells.get('capability', ''))))
    return rows


def _free_rows(root: Path, slug: str, fields: Mapping[str, str], rows: Sequence[Row]) -> list[Row]:
    """The *rows* task *slug* owns (``owner`` is its slug or under its ``modules:``) not yet in its backlog."""
    modules = taskmodules.modules_of(dict(fields))
    taken = {i.source for i in items(root, slug)}
    return [
        r
        for r in rows
        if r.id not in taken and (r.owner == slug or any(r.owner == m or r.owner.startswith(f'{m}/') for m in modules))
    ]


def _nothing(
    root: Path,
    slug: str,
    seat: str,
    tasks: Mapping[str, Mapping[str, str]],
    rows: Sequence[Row],
    *,
    skipped: Sequence[tuple[str, str]],
) -> str:
    """The refusal when nothing is left for this seat: what it skipped, what other seats hold, and the doors."""
    whom = f'seat {seat}' if seat else f'{slug} (its TASK.md names no seat:)'
    others: dict[str, int] = {}
    for other, fields in tasks.items():
        its = fields.get('seat', '').strip()
        if other == slug or (seat and its == seat):
            continue
        if n := len(_open_items(root, other)) + len(_free_rows(root, other, fields, rows)):
            others[its or '(no seat)'] = others.get(its or '(no seat)', 0) + n
    elsewhere = (
        f'{sum(others.values())} open item(s) for other seats: '
        + ', '.join(f'{k} ({v})' for k, v in sorted(others.items()))
        if others
        else 'no other seat holds an open item either'
    )
    passed = f'; skipped as assigned to another seat: {", ".join(f"{i} ({s})" for i, s in skipped)}' if skipped else ''
    return (
        f"no open item for {whom}: the {slug} backlog, its tasks' journal items and their {MAPS_DIR} rows are all "
        f'claimed or closed{passed}; {elsewhere}.\n'
        f'Door: the integrator adds one: python -m dev_lab.dev.task backlog add "<title>" --task {slug} '
        f'--source <#issue|D<n>> --estimate <n>d\n'
        f'See the queue: python -m dev_lab.dev.task backlog --task {slug}'
    )


def _scoped_nothing(slug: str, seat: str, skipped: Sequence[tuple[str, str]]) -> str:
    """The refusal of ``task next --task <slug>`` with no open item for *seat* there: the doors."""
    whom = f'seat {seat}' if seat else 'this task'
    passed = f'; skipped as assigned to another seat: {", ".join(f"{i} ({s})" for i, s in skipped)}' if skipped else ''
    return (
        f'no open item in the {slug} backlog for {whom}: its rows, journal items and {MAPS_DIR} rows are all claimed '
        f'or closed{passed}; --task serves only {slug}.\n'
        f'Door: the seat-wide queue: python -m dev_lab.dev.task next (without --task); see this one: '
        f'python -m dev_lab.dev.task backlog --task {slug}'
    )


def assigned_seat(text: str, seats: Iterable[str], default: str) -> str:
    """The seat *text* names (``seat: <s>``, ``for <s>`` or the bare seat name, any of *seats*), else *default*.

    Seats are named today only in prose: a backlog title ``-- S-1 for the integrator's contracts module``, a
    journal item's text, a map row's ``owner`` or ``capability``; so the known seats (every open task's ``seat:`` and
    the caller's) are searched as whole words, the first in the text winning.
    """
    found = [(m.start(), s) for s in set(seats) if s and (m := re.search(rf'(?<![\w-]){re.escape(s)}(?![\w-])', text))]
    return min(found)[1] if found else default


def _take(root: Path, task: str, source: str, title: str, mine: str, *, dry_run: bool) -> Item:
    """Enter *source* (``O<n>`` or a map row id) into *task*'s backlog, claimed (estimate ``0d``: unestimated)."""
    queue = items(root, task)
    n = max((int(i.id[1:]) for i in queue), default=0) + 1
    item = Item(f'B{n}', mine, 0.0, source, ' '.join(title.split()) or source)
    _write(root, task, [*queue, item], f'chore(tasks): {task} claim {source} as B{n}', dry_run=dry_run)
    return item


def _fallback(
    root: Path,
    tasks: Sequence[str],
    fields: Mapping[str, Mapping[str, str]],
    rows: Sequence[Row],
    *,
    mine: str,
    other: Callable[[str, str, str], bool],
    dry_run: bool,
) -> tuple[str, Item] | None:
    """The first open journal item, then map row, of *tasks* that *other* does not skip, now claimed."""
    for task in tasks:
        if found := next((o for o in _open_items(root, task) if not other(task, f'O{o.n}', o.text)), None):
            return task, _take(root, task, f'O{found.n}', found.text, mine, dry_run=dry_run)
    for task in tasks:
        owned = _free_rows(root, task, fields.get(task, {}), rows)
        if row := next((r for r in owned if not other(task, r.id, f'{r.owner} {r.title}')), None):
            return task, _take(root, task, row.id, row.title, mine, dry_run=dry_run)
    return None


@dataclass(frozen=True)
class Served:
    """What :func:`claim` served: the task, the item, and every ``(id, seat)`` it skipped as another seat's."""

    task: str
    item: Item
    skipped: tuple[tuple[str, str], ...] = ()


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
    rows: Sequence[Row] = (),
    *,
    seat: str = '',
    defer: tuple[str, ...] = (),
    reason: str = '',
    dry_run: bool = False,
    skip: Callable[[Item], bool] | None = None,
    skipped: str = '',
    scoped: bool = False,
) -> Served:
    """The seat's unfinished claim (D164: whichever session claimed it), else the first open item, now claimed.

    *seat* is the caller's seat, *slug*'s ``seat:`` when not given (no seat is derived, D480). The order: *slug*'s
    backlog; then, over *slug* and the tasks whose ``seat:`` is *seat* (by slug), each task's open journal items
    ``O<n>``; then the map *rows* (:func:`map_rows`) each task owns. An item whose text names another seat, or whose
    task's ``seat:`` is another and its text names none (:func:`assigned_seat`), is skipped and listed. A journal
    item or row is claimed by entering it into its task's backlog with that source, so ``task backlog done`` retires
    it and no second session takes it. *defer* names *slug* items *session* cannot take, journaled with *reason*: a
    claim on one is released and it is skipped while its deferral lives (:func:`deferrals`). *dry_run* writes nothing.
    An item *skip* passes over (a weak host's native-heavy item) is never claimed; when nothing is served and *skip*
    passed one over, the refusal lists them and ends with *skipped*, the caller's cause and door. *scoped* (``task next
    --task X``) serves only *slug*: its claims, backlog, journal items and rows, in its own order; unscoped, the
    seat's unfinished claim in ANY open task (an integrator's :func:`assign` included) is served first.
    """
    if defer and not session:
        msg = 'no session to defer for; run inside a harness (CLAUDE_CODE_SESSION_ID)'
        raise TaskRefused(msg)
    reason = ' '.join(reason.split())
    with locked(root):
        fields = _open_fields(root)
        seat = seat or fields.get(slug, {}).get('seat', '').strip()
        mine = f'claimed:{seat or slug}'  # D164: the seat holds the claim, never the session
        known = [f.get('seat', '').strip() for f in fields.values()] + [seat]
        tasks = [slug, *(t for t, f in fields.items() if seat and f.get('seat', '').strip() == seat and t != slug)]
        tasks = [slug] if scoped else tasks
        held = tasks if scoped else [*tasks, *(t for t in fields if t not in tasks)]
        passed: list[tuple[str, str]] = []
        heavy: list[str] = []

        def other(task: str, ref: str, text: str) -> bool:
            owner = assigned_seat(text, known, fields.get(task, {}).get('seat', '').strip())
            if seat and owner and owner != seat:
                passed.append((ref if task == slug else f'{task}:{ref}', owner))
                return True
            if skip is not None and skip(Item(ref, 'open', 0, '', text)):
                heavy.append(ref if task == slug else f'{task}:{ref}')
                return True
            return False

        queue, wanted = _release(root, slug, defer, mine)
        mine_now = [d for d in [*deferrals(root, slug, queue), *(Deferral(d, session, reason) for d in wanted)]
                    if d.session == session]  # fmt: skip
        deferred = {d.id for d in mine_now}
        if queue != items(root, slug):  # a released claim is written first, whatever is served after
            _write(root, slug, queue, f'chore(tasks): {slug} defer {" ".join(wanted)}', dry_run=dry_run)
        served = next((Served(t, h) for t in held if (h := next((i for i in (queue if t == slug else items(root, t))
                                                                 if i.state == mine), None))), None)  # fmt: skip
        free = None if served else next(
            (i for i in queue if i.state == 'open' and i.id not in deferred and not other(slug, i.id, i.title)), None
        )  # fmt: skip
        if free is not None:
            item = Item(free.id, mine, free.days, free.source, free.title)
            _write(root, slug, [item if i.id == free.id else i for i in queue], f'chore(tasks): {slug} claim {item.id}',
                   dry_run=dry_run)  # fmt: skip
            served = Served(slug, item, tuple(passed))
        if served is None and (taken := _fallback(root, tasks, fields, rows, mine=mine, other=other, dry_run=dry_run)):
            served = Served(*taken, skipped=tuple(passed))
        if served is None:
            listed_ = ''.join(f'\n  {_deferred_line(d)}' for d in mine_now)
            weak = f'every open item for {slug} is skipped here ({", ".join(heavy)}): {skipped}' if heavy else ''
            empty = _scoped_nothing(slug, seat, passed) if scoped else _nothing(root, slug, seat, fields, rows,
                                                                                 skipped=passed)  # fmt: skip
            raise TaskRefused(weak or empty + listed_)
    if not dry_run:
        _journal_deferrals(slug, session, reason, [named for named in queue if named.id in wanted])
    return served


def _release(root: Path, slug: str, defer: tuple[str, ...], mine: str) -> tuple[list[Item], tuple[str, ...]]:
    """*slug*'s queue with *mine* released on the deferred items, and those ids; an unknown or done one is refused."""
    queue = items(root, slug)
    named = {i.id: i for i in queue}
    wanted = tuple(dict.fromkeys(d.upper() for d in defer))
    if unknown := [d for d in wanted if d not in named or named[d].state == 'done']:
        msg = f'cannot defer {", ".join(unknown)}: no unfinished item of the {slug} backlog; task backlog lists it'
        raise TaskRefused(msg)
    return [Item(i.id, 'open', i.days, i.source, i.title) if i.id in wanted and i.state == mine else i
            for i in queue], wanted  # fmt: skip


def _journal_deferrals(slug: str, session: str, reason: str, deferred: list[Item]) -> None:
    """Journal each *deferred* item: ``B<n> deferred by session <id> [item <digest>]: <reason>``."""
    if not deferred:
        return
    from dev_lab.dev._task_journal import append  # noqa: PLC0415 -- the journal door imports the ledger graph

    for i in deferred:
        append(slug, 'log', f'{i.id} deferred by session {session} [item {i.digest}]' +
               (f': {reason}' if reason else ''))  # fmt: skip


def migrate_claims(root: Path, *, dry_run: bool = False) -> str:
    """Rewrite every session-keyed claim (pre-D164) to its session's seat; the report (*dry_run*: nothing written).

    A holder that is no open task's ``seat:`` nor slug is a session; its seat is that of the task(s) holding its
    rows (a seatless task: the slug, as :func:`claim` keys it). A session whose rows map to more than one holder is
    left as it is and named.
    """
    with locked(root):
        fields = _open_fields(root)
        holder = {t: f.get('seat', '').strip() or t for t, f in fields.items()}
        known = set(holder.values()) | set(holder)
        queues = {t: items(root, t) for t in fields}
        seats: dict[str, set[str]] = {}
        for t, queue in queues.items():
            for i in queue:
                if i.state.startswith('claimed:') and (who := i.state.removeprefix('claimed:')) not in known:
                    seats.setdefault(who, set()).add(holder[t])
        said: list[str] = []
        for t, queue in queues.items():
            moved: list[Item] = []
            for i in queue:
                who = i.state.removeprefix('claimed:')
                if i.state.startswith('claimed:') and len(seats.get(who, ())) == 1:
                    moved.append(Item(i.id, f'claimed:{next(iter(seats[who]))}', i.days, i.source, i.title))
                    said.append(f'  {t} {i.id} {i.state} -> {moved[-1].state}')
                else:
                    moved.append(i)
            if moved != queue:
                _write(root, t, moved, f'chore(tasks): {t} claims bind to the seat (D164)', dry_run=dry_run)
    left = [f'  session {w}: rows under several seats ({", ".join(sorted(h))}); left as claimed -- the integrator '
            f'settles each row: task backlog done/reopen, or re-claim with task next --seat <seat>'
            for w, h in sorted(seats.items()) if len(h) > 1]  # fmt: skip
    if not said and not left:
        return '[task] nothing to migrate: every claim names a seat'
    head = f'[task] {"would migrate" if dry_run else "migrated"} {len(said)} session-keyed claim(s) to their seat'
    return '\n'.join([head, *said, *([f'[task] left {len(left)} session(s):', *left] if left else [])])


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


def rekey(root: Path, slug: str, item_id: str, seat: str, *, dry_run: bool = False) -> tuple[str, Item]:
    """The integrator re-keys claimed *item_id* of *slug*'s backlog to *seat* (D164); ``(old state, item)``.

    *seat* is a known seat: an open task's ``seat:`` or an open task's slug. *dry_run*: validated, nothing written.
    """
    if INTEGRATOR not in roles():
        msg = (
            f'backlog claim belongs to the integrator alone and this session does not hold the {INTEGRATOR} role (a '
            'consent credential: python -m dev_lab.dev.hpcaccount.session status); a seat takes its own work with '
            f'{DOOR} --seat <seat>'
        )
        raise TaskRefused(msg)
    with locked(root):
        fields = _open_fields(root)
        known = set(fields) | {s for f in fields.values() if (s := f.get('seat', '').strip())}
        if seat not in known:
            msg = f'{seat!r} is no known seat (an open task seat: or slug): {", ".join(sorted(known)) or "none"}'
            raise TaskRefused(msg)
        queue = items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        if not found.state.startswith('claimed:'):
            msg = f'{found.id} is {found.state}, not claimed; an open row is taken with {DOOR} --seat {seat}'
            raise TaskRefused(msg)
        item = Item(found.id, f'claimed:{seat}', found.days, found.source, found.title)
        _write(root, slug, [item if i.id == found.id else i for i in queue],
               f'chore(tasks): {slug} {item.id} claimed by {seat} (D164)', dry_run=dry_run)  # fmt: skip
    return found.state, item


def assign(root: Path, slug: str, item_id: str, seat: str, *, dry_run: bool = False) -> Item:
    """PROPOSED: the integrator directs OPEN *item_id* of *slug*'s backlog to *seat*; the item, now ``claimed:<seat>``.

    The seat's next unscoped ``task next`` serves it first (an unfinished claim leads, :func:`claim`); the journal
    records who assigned it. A non-integrator is refused with the door: ask the integrator. *dry_run*: validated,
    nothing written or journaled.
    """
    if INTEGRATOR not in roles():
        msg = (
            f'backlog assign belongs to the integrator alone and this session does not hold the {INTEGRATOR} role (a '
            'consent credential: python -m dev_lab.dev.hpcaccount.session status).\n'
            f'Door: ask the integrator to assign {item_id} to {seat}; a seat takes its own work with {DOOR}'
        )
        raise TaskRefused(msg)
    with locked(root):
        fields = _open_fields(root)
        known = set(fields) | {s for f in fields.values() if (s := f.get('seat', '').strip())}
        if seat not in known:
            msg = f'{seat!r} is no known seat (an open task seat: or slug): {", ".join(sorted(known)) or "none"}'
            raise TaskRefused(msg)
        queue = items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        if found.state != 'open':
            msg = (
                f'{found.id} is {found.state}, not open; a claimed row moves with task backlog claim {found.id} '
                f'--seat {seat} --task {slug}'
            )
            raise TaskRefused(msg)
        item = Item(found.id, f'claimed:{seat}', found.days, found.source, found.title)
        _write(root, slug, [item if i.id == found.id else i for i in queue],
               f'chore(tasks): {slug} {item.id} assigned to {seat}', dry_run=dry_run)  # fmt: skip
    if dry_run:
        return item
    from dev_lab.dev._task_journal import append  # noqa: PLC0415 -- the journal door imports the ledger graph

    append(slug, 'log', f'{item.id} assigned to seat {seat} by the integrator (session {session() or "unknown"})')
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
    """The Stop hook's reason: the branch's task still holds an open item of its seat, else ``None``; once per turn.

    An item :func:`claim` would skip as another seat's (:func:`assigned_seat`) never holds the stop: only work
    ``task next`` would serve here remains.
    """
    if payload.get('stop_hook_active'):
        return None
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    try:
        slug = taskledger.slug_on(taskledger.branch_of(cwd))
        root = taskledger.ledger()
        if not slug:
            return None
        queue = items(root, slug)
        fields = _open_fields(root) if queue else {}
    except LookupError, ValueError, OSError:
        return None
    seat = fields.get(slug, {}).get('seat', '').strip()
    known = [f.get('seat', '').strip() for f in fields.values()]

    def mine(i: Item) -> bool:
        owner = assigned_seat(i.title, known, seat)
        return not (seat and owner and owner != seat)

    free = next((i for i in queue if i.state == 'open' and mine(i)), None)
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

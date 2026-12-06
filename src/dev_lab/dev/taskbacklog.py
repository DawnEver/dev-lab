"""THE WORK QUEUE (PROPOSED, D267/D384): a task's ordered backlog, so no session on the task sits idle.

A task's backlog is ``<ledger>/<slug>/BACKLOG.md``, written only through the task door
(LEDGER-WRITES-THROUGH-ITS-DOOR), one item per line, in order::

    - B<n> <state> <estimate>d <source> -- <title>

*state* is ``open``, ``claimed:<session>`` or ``done``; *source* is the issue (``#12``) or ruling (``D4``) the item
answers; *estimate* is in working days. The doors:

* ``task backlog add "<title>" --source <ref> --estimate <n>d`` -- append an item (:func:`add`);
* ``task next`` -- the session's unfinished claim, else the first open item, else the first open journal item
  ``O<n>`` of the tasks sharing this task's ``seat:``, else the first open row of the checkout's integration
  ``migration/maps/*.toml`` whose ``owner`` is one of those tasks or under their ``modules:`` (:func:`map_rows`),
  claimed by this session (:func:`claim`); before it serves or lists, the ledger is fetched
  (:func:`dev_lab.dev.taskpublish.refresh`) and a copy it cannot make fresh is named with how far behind it is;
* ``task backlog done B<n>`` -- retire an item (:func:`done`); ``task backlog`` lists the queue;
* ``task backlog --check`` -- every open task whose unfinished work is under a week (:data:`WEEK_DAYS`), so the
  integrator refills it (:func:`check`);
* the Stop hook ``python -m dev_lab.dev.taskbacklog stop`` -- a main session whose branch's task still holds an open
  item is held ONCE per turn (``stop_hook_active`` lets the next stop through), naming the item and ``task next``.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.log import emit

from dev_lab.dev import native_session, taskjournal, taskledger, taskmodules
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev.checkout import git_out

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = [
    'DOOR',
    'FILE',
    'MAPS_DIR',
    'MAPS_REF',
    'WEEK_DAYS',
    'Item',
    'Row',
    'Served',
    'add',
    'assigned_seat',
    'check',
    'claim',
    'done',
    'items',
    'listed',
    'main',
    'map_rows',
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


def _write(root: Path, slug: str, queue: list[Item], message: str) -> None:
    (root / slug / FILE).write_text(''.join(i.line + '\n' for i in queue), encoding='utf-8', newline='\n')
    commit(root, message, f'{slug}/{FILE}')


def _open_task(root: Path, slug: str) -> None:
    try:
        taskledger.task_in(root, slug)
    except ValueError as gone:
        msg = f'no open task {slug}: {gone}'
        raise TaskRefused(msg) from None


def add(root: Path, slug: str, title: str, *, source: str, estimate: str) -> Item:
    """Append an open item to *slug*'s backlog; the item."""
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
        _write(root, slug, [*queue, item], f'chore(tasks): {slug} backlog add B{n}')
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


#: The ref whose maps :func:`map_rows` reads: what integration holds, never the checkout's possibly stale branch.
MAPS_REF: Final = 'refs/remotes/origin/integrate/main'
#: The directory of locked maps (:mod:`dev_lab.dev.famtests.moduleowners`) in a consumer's tree.
MAPS_DIR: Final = 'migration/maps'


def map_rows(checkout: Path) -> list[Row]:
    """Every ``status = "open"`` row with an ``id`` and ``owner`` in *checkout*'s integration maps, in file order."""
    listed = git_out(checkout, 'ls-tree', '--name-only', f'{MAPS_REF}:{MAPS_DIR}')
    rows: list[Row] = []
    for name in sorted((listed or '').split()):
        if not name.endswith('.toml') or (text := git_out(checkout, 'show', f'{MAPS_REF}:{MAPS_DIR}/{name}')) is None:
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


def assigned_seat(text: str, seats: Iterable[str], default: str) -> str:
    """The seat *text* names (``seat: <s>``, ``for <s>`` or the bare seat name, any of *seats*), else *default*.

    Seats are named today only in prose: a backlog title ``-- S-1 for the integrator's contracts module``, a
    journal item's text, a map row's ``owner`` or ``capability``; so the known seats (every open task's ``seat:`` and
    the caller's) are searched as whole words, the first in the text winning.
    """
    found = [(m.start(), s) for s in set(seats) if s and (m := re.search(rf'(?<![\w-]){re.escape(s)}(?![\w-])', text))]
    return min(found)[1] if found else default


def _take(root: Path, task: str, source: str, title: str, mine: str) -> Item:
    """Enter *source* (``O<n>`` or a map row id) into *task*'s backlog, claimed (estimate ``0d``: unestimated)."""
    queue = items(root, task)
    n = max((int(i.id[1:]) for i in queue), default=0) + 1
    item = Item(f'B{n}', mine, 0.0, source, ' '.join(title.split()) or source)
    _write(root, task, [*queue, item], f'chore(tasks): {task} claim {source} as B{n}')
    return item


def _fallback(
    root: Path,
    tasks: Sequence[str],
    fields: Mapping[str, Mapping[str, str]],
    rows: Sequence[Row],
    *,
    mine: str,
    other: Callable[[str, str, str], bool],
) -> tuple[str, Item] | None:
    """The first open journal item, then map row, of *tasks* that *other* does not skip, now claimed."""
    for task in tasks:
        if found := next((o for o in _open_items(root, task) if not other(task, f'O{o.n}', o.text)), None):
            return task, _take(root, task, f'O{found.n}', found.text, mine)
    for task in tasks:
        owned = _free_rows(root, task, fields.get(task, {}), rows)
        if row := next((r for r in owned if not other(task, r.id, f'{r.owner} {r.title}')), None):
            return task, _take(root, task, row.id, row.title, mine)
    return None


@dataclass(frozen=True)
class Served:
    """What :func:`claim` served: the task, the item, and every ``(id, seat)`` it skipped as another seat's."""

    task: str
    item: Item
    skipped: tuple[tuple[str, str], ...] = ()


def claim(root: Path, slug: str, session: str, rows: Sequence[Row] = (), *, seat: str = '') -> Served:
    """*session*'s unfinished claim, else the first open item it may take, now claimed (:class:`Served`).

    *seat* is the caller's seat, *slug*'s ``seat:`` when not given (no seat is derived, D480). The order: *slug*'s
    backlog; then, over *slug* and the tasks whose ``seat:`` is *seat* (by slug), each task's open journal items
    ``O<n>``; then the map *rows* (:func:`map_rows`) each task owns. An item whose text names another seat, or whose
    task's ``seat:`` is another and its text names none (:func:`assigned_seat`), is skipped and listed. A journal
    item or row is claimed by entering it into its task's backlog with that source, so ``task backlog done`` retires
    it and no second session takes it.
    """
    if not session:
        msg = 'no session to claim for; run inside a harness (CLAUDE_CODE_SESSION_ID)'
        raise TaskRefused(msg)
    mine = f'claimed:{session}'
    with locked(root):
        fields = _open_fields(root)
        seat = seat or fields.get(slug, {}).get('seat', '').strip()
        known = [f.get('seat', '').strip() for f in fields.values()] + [seat]
        tasks = [slug, *(t for t, f in fields.items() if seat and f.get('seat', '').strip() == seat and t != slug)]
        skipped: list[tuple[str, str]] = []

        def other(task: str, ref: str, text: str) -> bool:
            owner = assigned_seat(text, known, fields.get(task, {}).get('seat', '').strip())
            if seat and owner and owner != seat:
                skipped.append((ref if task == slug else f'{task}:{ref}', owner))
                return True
            return False

        for task in tasks:
            if held := next((i for i in items(root, task) if i.state == mine), None):
                return Served(task, held)
        queue = items(root, slug)
        if free := next((i for i in queue if i.state == 'open' and not other(slug, i.id, i.title)), None):
            item = Item(free.id, mine, free.days, free.source, free.title)
            _write(root, slug, [item if i.id == free.id else i for i in queue], f'chore(tasks): {slug} claim {item.id}')
            return Served(slug, item, tuple(skipped))
        if (taken := _fallback(root, tasks, fields, rows, mine=mine, other=other)) is not None:
            return Served(*taken, skipped=tuple(skipped))
        raise TaskRefused(_nothing(root, slug, seat, fields, rows, skipped=skipped))


def done(root: Path, slug: str, item_id: str) -> Item:
    """Mark *item_id* of *slug*'s backlog done; the item."""
    with locked(root):
        queue = items(root, slug)
        found = next((i for i in queue if i.id == item_id.upper()), None)
        if found is None:
            msg = f'no item {item_id} in the {slug} backlog; task backlog lists it'
            raise TaskRefused(msg)
        item = Item(found.id, 'done', found.days, found.source, found.title)
        _write(root, slug, [item if i.id == found.id else i for i in queue], f'chore(tasks): {slug} done {item.id}')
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


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None, out: TextIO | None = None) -> int:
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
        print(json.dumps({'decision': 'block', 'reason': reason}), file=out or sys.stdout)
    return 0


def session() -> str:
    """The running harness session's native id, or ``''`` outside one."""
    running = native_session.current()
    return native_session.split(running)[1] if running else ''


if __name__ == '__main__':
    sys.exit(main())


__provenance__ = ('original',)

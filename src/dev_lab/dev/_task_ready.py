"""Which backlog items ``task next`` may serve now, and the alarm when a seat runs short (D586 M2).

An item is READY when it is open, not another seat's (:func:`taskbacklog.assigned_seat`) and not waiting on a user
receipt: an open question of the ledger (``task ask --blocks <ref>``) blocks it, or its title marks it ``PROPOSED``
(D267: proposed work waits for the user's review). ``task next`` skips a waiting item, names the question it waits
on, and alarms the seat when fewer than :data:`READY_FLOOR` ready items stay behind the one it serves, or when the
seat holds no task in the ledger at all (D586 M3).
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons.log import emit

from dev_lab.dev import ephemeralbox, hostclass, licenseclaim, native_session, taskbacklog, taskjournal, taskmodules
from dev_lab.dev._task_io import TaskRefused

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

#: Fewer ready items than this behind the served one alarms the seat (D586 M2).
READY_FLOOR = 5
_PROPOSED = re.compile(r'\bPROPOSED\b')
RECEIPT_DOOR = 'answer it (python -m dev_lab.dev.task asks lists the open questions), or take another item'


def shown(item: taskbacklog.Item) -> str:
    """The served *item*'s line, with what it states wrongly named beside it (LICENSE-FACT-IS-DECLARED)."""
    return item.line + licenseclaim.note(item.title, item.id, item.state)


def waiting(root: Path, slug: str) -> dict[str, str]:
    """``{item ref of *slug*: what it waits on}``: every open task's open questions and live rulings that block it."""
    found: dict[str, str] = {}
    for task in taskmodules.open_slugs(root):
        record = taskjournal.record(root / task, strict=False)
        if record is None:
            continue
        replaced = taskjournal.superseded(record.journal)
        rows = [(one.blocks, f'a user receipt ({task}:Q{one.n})') for one in record.journal.asks if one.open]
        rows += [
            (refs, f'the ruling {task}:D{n} (until one supersedes it)')
            for n, refs in record.journal.blocks.items()
            if f'D{n}' not in replaced
        ]
        for ref, cause in ((ref, cause) for refs, cause in rows for ref in refs):
            where, _, bare = ref.rpartition(':')
            if (where or task) == slug:
                found.setdefault(bare, cause)
    return found


def receipt_of(blocked: dict[str, str], ref: str, title: str) -> str:
    """The receipt or ruling item *ref* titled *title* waits on, ``''`` when none."""
    return blocked.get(ref) or ('a user receipt (its PROPOSED mark)' if _PROPOSED.search(title) else '')


def skip_waiting(
    root: Path, slug: str, other: Callable[[taskbacklog.Item], bool] | None, door: str
) -> tuple[Callable[[taskbacklog.Item], bool], str, list[str]]:
    """*other* (a caller's skip, *door* its cause) widened by the receipt skip; the skipped lines fill as it runs."""
    blocked, passed = waiting(root, slug), list[str]()

    def skip(item: taskbacklog.Item) -> bool:
        if receipt := receipt_of(blocked, item.id, item.title):
            passed.append(f'[task] skipped {item.id}: waiting on {receipt}\n')
            return True
        return other is not None and other(item)

    said = f'items waiting on a user receipt or held by a live ruling are skipped.\nDoor: {RECEIPT_DOOR}'
    return skip, f'{door}\n{said}' if door else said, passed


def passed(waiting_lines: Sequence[str], others: Sequence[tuple[str, str]]) -> str:
    """The skipped lines ``task next`` prints first: items waiting on a receipt, then items of another seat."""
    return ''.join(waiting_lines) + ''.join(f'[task] skipped {ref}: assigned to {owner}\n' for ref, owner in others)


def joined(*lines: str) -> str:
    """The non-empty *lines*, one per line."""
    return '\n'.join(line for line in lines if line)


def homeless(root: Path, seat: str) -> str:
    """The alarm of a *seat* that holds no task in the ledger (D586 M3), else ``''``."""
    if not seat or seat in taskmodules.seats(root):
        return ''
    return (
        f'[task] ALARM: seat {seat} holds no task in the ledger (D586 M3). Door: the integrator gives it one '
        f'(ASSIGN-BY-MODULE): python -m dev_lab.dev.task seat <slug> {seat}'
    )


def alarm(root: Path, slug: str, seat: str) -> str:
    """The seat's alarms after a served item: :func:`homeless` and :func:`short`; ``''`` when neither sounds."""
    return joined(homeless(root, seat), short(root, slug, seat))


def claim(
    root: Path, slug: str, cwd: Path, light: tuple[Callable[[taskbacklog.Item], bool] | None, str], *, seat: str,
    defer: tuple[str, ...], reason: str, dry_run: bool, scoped: bool = False,
) -> tuple[taskbacklog.Served, list[str]]:  # fmt: skip
    """:func:`taskbacklog.claim` over only ready items (*light*: a light host's skip and door); its skipped lines.

    A refusal leads with :func:`homeless`: a seat holding no task is the cause before an empty queue is.
    """
    skip, skipped, waits = skip_waiting(root, slug, *light)
    try:
        served = taskbacklog.claim(root, slug, taskbacklog.session(), taskbacklog.map_rows(cwd), skip=skip,
                                   skipped=skipped, seat=seat, defer=defer, reason=reason,
                                   dry_run=dry_run, scoped=scoped)  # fmt: skip
    except TaskRefused as refused:
        if said := homeless(root, seat):
            raise TaskRefused(joined(said, str(refused))) from None
        raise
    return served, waits


def short(root: Path, slug: str, seat: str) -> str:
    """The seat's alarm line when fewer than :data:`READY_FLOOR` ready items remain in *slug*'s backlog, else ``''``."""
    fields = taskmodules.fields_of(root, slug)
    owner = fields.get('seat', '').strip()
    seat = seat or owner
    known, blocked = [*taskmodules.seats(root), seat], waiting(root, slug)
    ready = [
        i for i in taskbacklog.items(root, slug)
        if i.state == 'open' and not receipt_of(blocked, i.id, i.title)
        and taskbacklog.assigned_seat(i.title, known, owner) in {'', seat}
    ]  # fmt: skip
    if len(ready) >= READY_FLOOR:
        return ''
    return (
        f'[task] ALARM: seat {seat or slug} holds {len(ready)} ready item{"s" if len(ready) != 1 else ""} after this '
        f'one (fewer than {READY_FLOOR}, D586 M2). Door: refill with python -m dev_lab.dev.task backlog add '
        f'"<item>" --source <ref> --estimate <d> --task {slug}, or answer the receipts it waits on (task asks)'
    )


def light_skip(root: Path, fields: dict[str, str]) -> tuple[Callable[[taskbacklog.Item], bool] | None, str]:
    """On a light host, ``task next``'s skip of native-heavy items (goal or title, :mod:`hostclass`) and its door."""
    if not hostclass.light_here(machine := native_session.machine_name()):
        return None, ''
    goal = hostclass.heavy_work(fields.get('description', ''))
    skipped = (
        f'light host: {machine} ({hostclass.describe(machine)}) takes no native-heavy item (a goal or title naming '
        f'{hostclass.HEAVY_WORK.pattern}).\nDoor: reassign to a strong host -- strong seats: '
        f'{hostclass.strong_seats(taskmodules.seats(root))}'
    )
    return (lambda item: goal or hostclass.heavy_work(item.title)), skipped


def precheck(parser: argparse.ArgumentParser, args: argparse.Namespace, cwd: Path | None) -> int | None:
    """An exit code when the run must stop before it starts (an ephemeral box mid-rebuild); else ``None``."""
    if rebuilding := ephemeralbox.refusal(cwd or Path.cwd()):  # an ephemeral box mid-rebuild: the ETA
        emit(rebuilding, err=True)
        return 2
    if args.source_only and args.verb != 'start':
        parser.error('--source-only applies only to task start; omit it for an existing task or worktree')
    if args.reason_file:
        args.reason = _read_reason(args.reason_file)
    return None


def _read_reason(path: str) -> str:
    """The reason in file *path* ('-': stdin), read as UTF-8 so no code page crosses it (argv on Windows can)."""
    if path == '-':
        return sys.stdin.buffer.read().decode('utf-8') if isinstance(sys.stdin, io.TextIOWrapper) else sys.stdin.read()
    return Path(path).read_text(encoding='utf-8')

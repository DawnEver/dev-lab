"""A task's RECORD, for :mod:`dev_lab.dev.task`: its slug checked, one journal line written, its status read.

Split out of :mod:`dev_lab.dev.task` (2026-11-25, MODULE-SIZE-ALARM) along its own seam: that module is the verbs
and the CLI; this one is what they read and write in ONE task folder of the ledger.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskauthority, taskjournal, taskledger
from dev_lab.dev._task_io import TaskRefused, commit, today
from dev_lab.dev.taskjournal import LINE
from dev_lab.dev.taskledger import ledger
from dev_lab.dev.translations import find_cjk

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_lab.dev.taskjournal import Record

__all__ = [
    'ARCHIVE',
    'STATUS_BYTES',
    'append_line',
    'archived',
    'check_seat',
    'check_text',
    'clip',
    'current',
    'land_field',
    'landed',
    'one_line',
    'open_record',
    'read',
    'slug_of',
    'status',
    'task_head',
]

#: The reserved directory closed tasks move under: ``archive/<YYYY-MM-DD>/<slug>/``.
ARCHIVE: Final = 'archive'
SLUG: Final = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
#: A seat name: one token, as every seat an open task holds (``<host>-<n>``, ``<host>-<role>``), never a sentence.
SEAT: Final = re.compile(r'[A-Za-z0-9][\w.-]*')
#: The status a verb prints stays under this many bytes.
STATUS_BYTES: Final = 2048
#: A seat value holding a second seat (a list) or a non-module split key: row-id parity or a row-id range.
_SPLIT: Final = re.compile(
    r'[,;+&]|\band\b|\b(?:odd|even|parity|rows?|row-?ids?|ranges?)\b|(?<![\w-])#?\d+\s*-\s*#?\d+', re.IGNORECASE
)


def slug_of(slug: str) -> str:
    if not SLUG.fullmatch(slug or '') or slug == ARCHIVE:
        msg = f'a task slug is kebab-case and never "{ARCHIVE}" (the closed tasks), got {slug!r}'
        raise TaskRefused(msg)
    return slug


def one_line(text: str, what: str) -> str:
    if not text or re.search(r'[\r\n]', text):
        msg = f'{what} is one non-empty line of text'
        raise TaskRefused(msg)
    if found := find_cjk(text):
        msg = f'{what} holds non-English script ({"".join(c for _, _, c in found[:8])}): write it in English'
        raise TaskRefused(msg)
    return text


def check_text(text: str, what: str) -> str:
    """*text* as a TASK.md front-matter value: one English line holding no double quote."""
    if '"' in one_line(text, what):
        msg = f'{what} holds no double quote'
        raise TaskRefused(msg)
    return text


def check_seat(seat: str) -> str:
    """*seat* as ONE task seat (ASSIGN-BY-MODULE, D488): no second seat, no row-id parity or other non-module split."""
    check_text(seat, 'the task seat')
    if found := _SPLIT.search(seat):
        msg = (
            f'task seat {seat!r} splits the task ({found.group(0).strip()!r}): ASSIGN-BY-MODULE -- one seat per task, '
            'never split by row-id parity, a row range or any non-module key; a cross-module move of the whole task '
            'needs a user ruling and `task seat <slug> <seat>`'
        )
        raise TaskRefused(msg)
    if not SEAT.fullmatch(seat):
        msg = (
            f'task seat {seat!r} is no seat name (B160): a seat is ONE name such as <host>-<n> (letters, digits, '
            "'.', '_', '-'), never a goal or a reason.\nDoor: python -m dev_lab.dev.task request seat <slug> <seat>; "
            'the reason belongs in the journal'
        )
        raise TaskRefused(msg)
    return seat


def open_record(root: Path, slug: str, *, strict: bool = True) -> Record:
    found = taskjournal.record(root / slug_of(slug), strict=strict)
    if found is None or found.status != 'open':
        msg = f'no open task {slug} in the ledger {root.as_posix()}; its journal is final once closed'
        raise TaskRefused(msg)
    return found


def append_line(found: Record, label: str, text: str, date: str | None, *, dry_run: bool = False) -> str:
    line = f'- {date or today()} {label}: {text}'
    if not LINE.match(line):
        msg = f'bad journal line {line!r}'
        raise TaskRefused(msg)
    if dry_run:
        return line
    with (found.dir / 'JOURNAL.md').open('a', encoding='utf-8', newline='\n') as out:
        out.write(line + '\n')
    return line


def archived(slug: str) -> Path | None:
    days = sorted((ledger() / ARCHIVE).glob(f'*/{slug_of(slug)}/TASK.md'), reverse=True)
    return days[0].parent if days else None


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else f'{text[: n - 3]}...'


def accountable(found: Record) -> list[str]:
    """Who answers for an open task to its end, and a task that names no module said (user ruling integrator D274).

    The seat is the record; which session sits on it now is live, so it is read (``mail who``), never written here.
    """
    if found.status != 'open':
        return []
    seat = found.fields.get('seat', '').strip()
    lines = [
        f'answers for it: {seat} (its session now: python -m dev_lab.dev.mail who)'
        if seat
        else f'answers for it: NOBODY -- door: python -m dev_lab.dev.task request seat {found.slug} <SEAT>'
    ]
    if found.fields.get('modules', '').strip() in {'', '[]'}:
        lines.append(f'modules: none named -- door: python -m dev_lab.dev.task request modules {found.slug} <path>...')
    return lines


def status(found: Record) -> str:
    journal = found.journal
    handoffs = [ln for ln in (found.dir / 'JOURNAL.md').read_text(encoding='utf-8').splitlines() if ' handoff: ' in ln]
    head = [f'task {found.slug} ({found.status}, authority {found.authority or "none"}): {clip(found.goal, 300)}']
    if issue := found.fields.get('issue'):
        head.append(f'identity: {issue}')
    if found.authority and (said := taskauthority.problem(ledger(), found.slug, found.authority)):
        head.append(f'authority {said[0]}: {said[1]}')
    head += accountable(found)
    items = [f'  O{i.n} {clip(i.text, 100)}' for i in found.open_items]
    tail = [
        f'decisions: {len(journal.decisions)}',
        *(f'  D{n} ({d}) {clip(t, 100)}' for n, d, t in journal.decisions[-3:]),
    ]
    tail += [f'last handoff: {clip(handoffs[-1], 160)}'] if handoffs else []
    tail.append(f'whole record: python -m dev_lab.dev.task show {found.slug}')
    shown = len(items)
    while True:
        more = [f'  +{len(items) - shown} more'] if shown < len(items) else []
        text = '\n'.join([*head, f'open items: {len(items)}', *items[:shown], *more, *tail])
        if shown == 0 or len(text.encode('utf-8')) <= STATUS_BYTES:
            return text
        shown -= 1


def landed(found: Record, authority: str) -> bool:
    """Whether grant *authority*'s field write landed in task *found*: its journal holds the line naming it."""
    return f'(authority {authority})' in (found.dir / 'JOURNAL.md').read_text(encoding='utf-8')


def land_field(
    root: Path, found: Record, verb: str, *, said: Callable[[str], str], rewrite: Callable[[str], str], message: str,
    date: str | None, dry_run: bool, authority: str | None = None,
) -> str:  # fmt: skip
    """Write one TASK.md field of task *found* under the user's *verb* grant; the journal line (B162).

    ATOMIC: the field (*rewrite* of TASK.md's text) and its journal line (*said* of the grant id) land in ONE ledger
    commit, and only THEN is the grant recorded consumed; a write or commit that fails restores both files and leaves
    the grant unspent, refused naming its cause. *authority*: a grant already recorded consumed whose write never
    landed (:func:`landed`) -- finished with no second spend.
    """
    grant = authority or taskauthority.consume(root, verb, found.slug, dry_run=True)
    line = append_line(found, 'progress', said(grant), date, dry_run=True)
    if dry_run:
        return line
    head, journal = found.dir / 'TASK.md', found.dir / 'JOURNAL.md'
    before = head.read_text(encoding='utf-8'), journal.read_text(encoding='utf-8')
    try:
        head.write_text(rewrite(before[0]), encoding='utf-8')
        append_line(found, 'progress', said(grant), date)
        commit(root, message, found.slug)
    except (TaskRefused, OSError) as failed:
        head.write_text(before[0], encoding='utf-8')
        journal.write_text(before[1], encoding='utf-8')
        cause = str(failed).partition('\nDoor:')[0]
        msg = (
            f'{verb} {found.slug} was not written, so grant {grant} stays unspent: {cause}.\nDoor: clear the cause (a '
            f'stale {(root / ".git" / "index.lock").as_posix()} left by a dead git is removed once no git runs in the '
            'ledger), then run the same verb again'
        )
        raise TaskRefused(msg) from None
    if authority is None:
        try:
            taskauthority.consume(root, verb, found.slug, grant=grant)
        except TaskRefused as unshared:
            msg = (
                f'{verb} {found.slug} landed and grant {grant} is spent here, but its shared record failed: {unshared}'
                '.\nDoor: python -m dev_lab.dev.taskgrantstore share-history'
            )
            raise TaskRefused(msg) from None
    return line


def current(cwd: Path) -> str | None:
    """The slug of the OPEN task the branch at *cwd* names, else ``None`` (a tolerant read)."""
    slug = taskledger.slug_on(taskledger.branch_of(cwd))
    if slug is None:
        return None
    taskledger.refuse_retired_store(cwd)
    found = taskjournal.record(ledger() / slug, strict=False)
    return slug if found is not None and found.status == 'open' else None


def read(slug: str) -> Record | None:
    """The OPEN task *slug*, its journal read strictly; ``None`` when no such task is open."""
    found = taskjournal.record(ledger() / slug_of(slug))
    return found if found is not None and found.status == 'open' else None


def task_head(slug: str, goal: str, authority: str, issue: str, date: str, *, seat: str = '', modules: str = '') -> str:
    """TASK.md as ``task open`` writes it; *modules* is its whole ``modules:`` line, ``''`` for none."""
    return '\n'.join((
        '---', f'name: {slug}', f'description: "{goal}"', 'kind: task', 'opened_by: user', f'authority: {authority}',
        f'issue: {issue}', f'created: {date}', 'status: open', *([f'seat: {seat}'] if seat else []),
        *([modules] if modules else []), '---', '',
        f'# {slug}', '', f'Goal: {goal}', '',
        f'Identity: {issue} -- this directory journals that one issue.', '',
        'Progress, decisions (Dn), open items (On) and handoffs are in JOURNAL.md (append-only).', '',
    ))  # fmt: skip

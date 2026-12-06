"""A task's RECORD, for :mod:`dev_lab.dev.task`: its slug checked, one journal line written, its status read.

Split out of :mod:`dev_lab.dev.task` (2026-11-25, MODULE-SIZE-ALARM) along its own seam: that module is the verbs
and the CLI; this one is what they read and write in ONE task folder of the ledger.

A WEAK SEAT TAKES NO HEAVY WORK (user ruling 2026-12-06): a seat whose host declares fewer than
:data:`dev_lab.dev.devschema.WEAK_CORES` cores (:func:`dev_lab.dev.devschema.weak`) is never assigned a native build,
a long solve or a JMAG item (:data:`HEAVY`, read from the item's title or the task's goal): ``task open --seat``,
``task seat`` and ``task next`` refuse it through :func:`weak_seat_refusal`, door "reassign to a strong host".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.config import section

from dev_lab.dev import devprofile, devschema, taskauthority, taskjournal, taskledger
from dev_lab.dev._task_io import TaskRefused, today
from dev_lab.dev.cjk import find_cjk
from dev_lab.dev.taskjournal import LINE
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from dev_lab.dev.taskjournal import Record

__all__ = [
    'ARCHIVE',
    'HEAVY',
    'STATUS_BYTES',
    'append_line',
    'archived',
    'check_seat',
    'check_text',
    'clip',
    'current',
    'host_dev',
    'one_line',
    'open_record',
    'read',
    'slug_of',
    'status',
    'task_head',
    'weak_seat_refusal',
]

#: The reserved directory closed tasks move under: ``archive/<YYYY-MM-DD>/<slug>/``.
ARCHIVE: Final = 'archive'
SLUG: Final = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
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


#: The work a weak seat never takes (user ruling 2026-12-06): a native build, a long solve, a JMAG item.
HEAVY: Final = re.compile(r'\b(?:native[ -]build|cargo|maturin|long[ -]solve|jmag)\b', re.IGNORECASE)
#: A seat ``<machine>-<n>`` (one of a machine's sessions) or ``<login>@<machine>``: the machine is the host file's name.
_SEAT_MACHINE: Final = re.compile(r'^(?:[^@]*@)?(?P<machine>.+?)(?:-\d+)?$')

#: Why a host file cannot be read: absent, no default profile, malformed.
_UNREADABLE: Final = (LookupError, TypeError, OSError, ValueError)


def host_dev(machine: str) -> Mapping[str, Any] | None:
    """*machine*'s declared ``[dev]`` from the config source this machine renders from; ``None`` when unreadable."""
    source = cast('Mapping[str, Any]', section('devhost')).get('source')
    if not source:
        return None
    try:
        declared, unmanaged = devprofile.host_declaration(Path(source), machine)
    except _UNREADABLE:
        return None
    return None if unmanaged else declared.get('dev', {})


def weak_seat_refusal(seat: str, work: str) -> str | None:
    """Why *seat* may not take *work* (an item title or a task goal): heavy work on a weak host; else ``None``."""
    if not (found := HEAVY.search(work)):
        return None
    machine = cast('re.Match[str]', _SEAT_MACHINE.match(seat))['machine']  # the pattern matches every string
    dev = host_dev(machine)
    if dev is None or not devschema.weak(dev):
        return None
    cores = dev['resources']['cores']
    return (
        f'seat {seat} runs on {machine}, a weak host ({cores} cores < {devschema.WEAK_CORES}), and {work!r} is '
        f'{found.group(0)} work (user ruling 2026-12-06). Door: reassign to a strong host '
        '(task seat <slug> <seat on a host of 8 or more cores>)'
    )


def check_seat(seat: str, work: str = '') -> str:
    """*seat* as ONE task seat (ASSIGN-BY-MODULE, D488): no second seat, no row-id parity or other non-module split.

    With *work* (the task's goal), a weak seat given heavy work is refused too (:func:`weak_seat_refusal`).
    """
    check_text(seat, 'the task seat')
    if why := weak_seat_refusal(seat, work):
        raise TaskRefused(why)
    if found := _SPLIT.search(seat):
        msg = (
            f'task seat {seat!r} splits the task ({found.group(0).strip()!r}): ASSIGN-BY-MODULE -- one seat per task, '
            'never split by row-id parity, a row range or any non-module key; a cross-module move of the whole task '
            'needs a user ruling and `task seat <slug> <seat>`'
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


def status(found: Record) -> str:
    journal = found.journal
    handoffs = [ln for ln in (found.dir / 'JOURNAL.md').read_text(encoding='utf-8').splitlines() if ' handoff: ' in ln]
    head = [f'task {found.slug} ({found.status}, authority {found.authority or "none"}): {clip(found.goal, 300)}']
    if issue := found.fields.get('issue'):
        head.append(f'identity: {issue}')
    if found.authority and (said := taskauthority.problem(ledger(), found.slug, found.authority)):
        head.append(f'authority {said[0]}: {said[1]}')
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

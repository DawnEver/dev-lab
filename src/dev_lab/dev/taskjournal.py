"""A TASK'S RECORD, READ: ``TASK.md`` frontmatter and the append-only ``JOURNAL.md`` grammar (user ruling 2026-11-23).

Pure reading, no writes: :mod:`dev_lab.dev.task` is the one writer. A journal line is
``- <YYYY-MM-DD> <tag>: <text>``, its tag one of ``opened``, ``progress``, ``handoff``, ``closed``, ``D<n>`` (a
decision) or ``O<n> open`` / ``O<n> closed`` (an item). Only ``D<n>`` and ``O<n> open`` MINT an id.

A DECISION CARRIES ITS DATA in one bracket after its id (#442 extension item 3, the layered journal):
``D<n> [subject acceptance, litz; authority user; supersedes D78:5, D278; cites D80; retracts D81; standing]``.
``subject`` (keys of the task's closed ``subjects.toml``) and ``authority`` (``user`` or ``integrator``) are REQUIRED:
a row without them is the retired shape, refused by :func:`parse` as :class:`Unshaped` naming the one-time migration
(``task migrate --propose``). ``supersedes`` names the rows or items ``D<n>:<item>`` it replaces, ``cites`` the rows
it read and keeps, ``retracts`` the rows it withdraws; ``standing`` makes it a standing order (the broadcast body,
:mod:`dev_lab.dev._task_broadcast`). A row's ``status`` (active, superseded, retracted) is DERIVED by
:func:`statuses` from the later rows, never written, so the journal stays append-only; :func:`active_on` is a
subject's active rows. :func:`superseded` derives the latest replacement of every cited id and :func:`rulings` the
topic read; no link is ever parsed from prose.

THE LEDGER IS MERGED BY UNION (``.gitattributes``: ``JOURNAL.md merge=union``), so two machines' journals can mint
one id twice. :func:`scan` reads TOLERANTLY -- every repeat recorded with its 1-based line and the next free id of
its kind, the FIRST ``O<n> open`` staying the item -- and is what current-task resolution and the renumbering amend
read, so the remedy can run. :func:`parse` is STRICT: a repeat is refused by :class:`RepeatedId`, naming the id, the
line and its door (:func:`amend_door`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

__all__ = [
    'CITED',
    'LINE',
    'Item',
    'Journal',
    'Record',
    'RepeatedId',
    'Unshaped',
    'active_on',
    'amend_door',
    'frontmatter',
    'parse',
    'record',
    'rulings',
    'scan',
    'statuses',
    'stems',
    'superseded',
]

#: THE grammar of one journal line.
LINE: Final = re.compile(
    r'^- (\d{4}-\d{2}-\d{2}) (opened|progress|handoff|closed|D(\d+)(?: \[([^\]]+)\])?|O(\d+) (open|closed)): (.*)$'
)
#: One cited id in a ``supersedes`` mark: a decision ``D<n>`` or one of its items ``D<n>:<item>``.
CITED: Final = re.compile(r'D(\d+)(?::(\d+))?')


@dataclass(frozen=True, slots=True)
class Item:
    """One open item ``O<n>``: its number, the date and text of its first ``open`` line, and whether it is open."""

    n: int
    date: str
    text: str
    open: bool


@dataclass(frozen=True, slots=True)
class Journal:
    """A journal read: decisions ``(n, date, text)``, items, each repeated mint ``(id, line)`` and the next free ids."""

    decisions: tuple[tuple[int, str, str], ...]
    items: tuple[Item, ...]
    repeats: tuple[tuple[str, int], ...]
    next_d: int
    next_o: int
    #: Each decision's ``supersedes`` mark: ``{n: ('D78:5', 'D278')}``.
    supersedes: dict[int, tuple[str, ...]] = field(default_factory=dict[int, tuple[str, ...]])
    #: The decisions marked ``standing``.
    standing: frozenset[int] = frozenset()
    #: Each decision's subjects, authority, ``cites`` and ``retracts`` marks.
    subjects: dict[int, tuple[str, ...]] = field(default_factory=dict[int, tuple[str, ...]])
    authority: dict[int, str] = field(default_factory=dict[int, str])
    cites: dict[int, tuple[str, ...]] = field(default_factory=dict[int, tuple[str, ...]])
    retracts: dict[int, tuple[str, ...]] = field(default_factory=dict[int, tuple[str, ...]])
    #: The decisions in the retired shape (no subject or no authority), oldest first.
    unshaped: tuple[int, ...] = ()

    def next_free(self, kind: str) -> str:
        """The next free id of *kind* (``D`` or ``O``)."""
        return f'{kind}{self.next_d if kind == "D" else self.next_o}'


class RepeatedId(ValueError):
    """A journal mints one id twice (a union merge): any citation of it is ambiguous."""


class Unshaped(ValueError):
    """A decision row in the retired shape: no ``subject`` or no ``authority`` in its bracket."""


#: The list marks of a decision's bracket, each a field of :class:`Journal`.
_LISTS: Final = ('subject', 'supersedes', 'cites', 'retracts')


def _read_marks(n: int, bracket: str, standing: set[int], marks: dict[str, dict[int, tuple[str, ...]]]) -> None:
    """Record decision *n*'s bracket marks into *standing* and *marks* (``{mark: {n: values}}``)."""
    for mark in (part.strip() for part in bracket.split(';')):
        key, _, value = mark.partition(' ')
        if mark == 'standing':
            standing.add(n)
        elif key in _LISTS or key == 'authority':
            marks[key][n] = tuple(c.strip() for c in value.split(','))


def scan(text: str) -> Journal:
    """Every journal line of *text*, read WITHOUT judging: repeats are recorded, never raised."""
    decisions: list[tuple[int, str, str]] = []
    marks: dict[str, dict[int, tuple[str, ...]]] = {key: {} for key in (*_LISTS, 'authority')}
    standing: set[int] = set()
    items: dict[int, dict[str, object]] = {}
    seen: set[str] = set()
    repeats: list[tuple[str, int]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if (m := LINE.match(line)) is None:
            continue
        minted = f'D{m[3]}' if m[3] else f'O{m[5]}' if m[6] == 'open' else None
        if minted is not None:
            if minted in seen:
                repeats.append((minted, number))
            seen.add(minted)
        if m[3]:
            decisions.append((int(m[3]), m[1], m[7]))
            _read_marks(int(m[3]), m[4] or '', standing, marks)
        elif m[5]:
            n = int(m[5])
            if m[6] == 'open':
                items.setdefault(n, {'date': m[1], 'text': m[7], 'open': True})
            elif n in items:
                items[n]['open'] = False
    return Journal(
        decisions=tuple(decisions),
        items=tuple(Item(n, str(i['date']), str(i['text']), bool(i['open'])) for n, i in items.items()),
        repeats=tuple(repeats),
        next_d=max((d[0] for d in decisions), default=0) + 1,
        next_o=max(items, default=0) + 1,
        supersedes=marks['supersedes'],
        standing=frozenset(standing),
        subjects=marks['subject'],
        authority={n: a[0] for n, a in marks['authority'].items()},
        cites=marks['cites'],
        retracts=marks['retracts'],
        unshaped=tuple(n for n, _, _ in decisions if n not in marks['subject'] or n not in marks['authority']),
    )


def statuses(journal: Journal) -> dict[int, str]:
    """Every decision's DERIVED status: ``retracted`` or ``superseded`` when a later row says so, else ``active``."""
    out = {n: 'active' for n, _, _ in journal.decisions}
    for kind, marks in (('superseded', journal.supersedes), ('retracted', journal.retracts)):
        for cited in (c for cites in marks.values() for c in cites if ':' not in c):
            if (n := int(cited.lstrip('D'))) in out and out[n] == 'active':
                out[n] = kind
    return out


def active_on(journal: Journal, subject: str) -> list[int]:
    """The ACTIVE decisions on *subject*, oldest first."""
    status = statuses(journal)
    return [n for n, _, _ in journal.decisions if status[n] == 'active' and subject in journal.subjects.get(n, ())]


def superseded(journal: Journal) -> dict[str, int]:
    """Every cited id (``D78`` or ``D78:5``) to the LATEST decision whose ``supersedes`` names it."""
    latest: dict[str, int] = {}
    for n in sorted(journal.supersedes):
        for cited in journal.supersedes[n]:
            latest[cited] = n
    return latest


def stems(text: str) -> set[str]:
    """The lower-case word stems of *text*: a word of five or more letters loses one plural or tense ending."""
    out: set[str] = set()
    for word in re.findall(r'[a-z0-9]+', text.lower()):
        stem = word
        for ending in ('ing', 'es', 'ed', 's'):
            if len(word) > len(ending) + 3 and word.endswith(ending):
                stem = word[: -len(ending)]
                break
        out.add(stem)
    return out


def _marks(n: int, journal: Journal, replaced: dict[str, int]) -> tuple[bool, str]:
    """Whether D*n* is wholly superseded, and its status mark (``LIVE``, ``SUPERSEDED by D<m>``, item marks)."""
    if (whole := replaced.get(f'D{n}')) is not None:
        return True, f'SUPERSEDED by D{whole}'
    items = sorted((int(c.split(':')[1]), m) for c, m in replaced.items() if c.startswith(f'D{n}:'))
    if items:
        return False, ', '.join(f'item {i} SUPERSEDED by D{m}' for i, m in items)
    cites = journal.supersedes.get(n)
    return False, 'LIVE' + (f' [supersedes {", ".join(cites)}]' if cites else '')


def rulings(
    journal: Journal, words: Sequence[str], synonyms: Mapping[str, Sequence[str]] | None = None, *,
    live_only: bool = False,
) -> list[str]:  # fmt: skip
    """The decisions matching EVERY one of *words* (a stem, or any phrase *synonyms* declares for it), one line each.

    Live unmarked rows first, then rows with a superseded item, then wholly superseded ones, each newest first;
    *live_only* drops the wholly superseded. No *words* matches every decision.
    """
    replaced, table = superseded(journal), synonyms or {}
    hits: list[tuple[int, int, str]] = []
    for n, date, text in journal.decisions:
        have = stems(text) | {f'd{n}'}
        if not all(any(stems(t) <= have for t in (w, *table.get(w.lower(), ()))) for w in words):
            continue
        whole, mark = _marks(n, journal, replaced)
        if whole and live_only:
            continue
        rank = 2 if whole else 0 if mark.startswith('LIVE') else 1
        hits.append((rank, -n, f'D{n} ({date}) {mark}: {text}'))
    return [line for _, _, line in sorted(hits)]


def amend_door(line: int, free: str, repeated: str) -> str:
    """The one remedy for a repeated id at *line*: renumber it to the next free id *free*."""
    return (
        f'python -m dev_lab.dev.task amend --line {line} "<line {line} with {repeated} renumbered to {free}>" '
        f'--reason "duplicate {repeated} after a union merge"'
    )


def parse(text: str, *, layered: bool = True) -> Journal:
    """:func:`scan`, STRICT: the first repeated id is refused naming it, its line and :func:`amend_door`.

    *layered* also refuses a retired-shape decision row (:class:`Unshaped`); only a closed task's final journal, which
    never migrates, is read without it.
    """
    journal = scan(text)
    if journal.repeats:
        repeated, line = journal.repeats[0]
        free = journal.next_free(repeated[0])
        msg = (
            f"the journal mints {repeated} again at line {line} (a union merge of two machines' journals), so a "
            f'citation of {repeated} is ambiguous.\nDoor: {amend_door(line, free, repeated)}'
        )
        raise RepeatedId(msg)
    if layered and journal.unshaped:
        n = journal.unshaped[0]
        msg = (
            f'D{n} carries no subject or authority: the journal is in the retired shape ({len(journal.unshaped)} '
            'row(s)); it migrates ONCE (FORMATS-MIGRATE-ONCE).\nDoor: python -m dev_lab.dev.task migrate --propose '
            '[<file>], review the file, then python -m dev_lab.dev.task migrate --apply <file>'
        )
        raise Unshaped(msg)
    return journal


#: A text split on ``---`` holds a frontmatter when it has three parts: before, inside and after it.
_FRONTMATTER_PARTS = 3


def frontmatter(text: str) -> dict[str, str]:
    """The ``key: value`` fields between the first two ``---`` lines of *text*; ``{}`` when there is none."""
    parts = text.split('---', 2)
    if len(parts) < _FRONTMATTER_PARTS:
        return {}
    return {k.strip(): v.strip() for k, _, v in (ln.partition(':') for ln in parts[1].splitlines()) if _}


@dataclass(frozen=True, slots=True)
class Record:
    """A task as its two files say it: TASK.md's fields and the journal read."""

    slug: str
    dir: Path
    fields: dict[str, str] = field(default_factory=dict)
    journal: Journal = field(default_factory=lambda: scan(''))

    @property
    def status(self) -> str:
        """``open`` or ``closed`` (``open`` when unstated)."""
        return self.fields.get('status') or 'open'

    @property
    def authority(self) -> str:
        """The authority id the user's open minted, ``''`` when none."""
        return self.fields.get('authority', '')

    @property
    def goal(self) -> str:
        """The one-line goal."""
        return self.fields.get('description', '').strip('"')

    @property
    def open_items(self) -> tuple[Item, ...]:
        """The items still open."""
        return tuple(i for i in self.journal.items if i.open)


def record(folder: Path, *, strict: bool = True, layered: bool = True) -> Record | None:
    """The task at *folder* (``TASK.md`` + ``JOURNAL.md``), or ``None`` with no TASK.md; *strict* :func:`parse`-s."""
    try:
        head = (folder / 'TASK.md').read_text(encoding='utf-8')
    except OSError:
        return None
    try:
        text = (folder / 'JOURNAL.md').read_text(encoding='utf-8')
    except OSError:
        text = ''
    try:
        journal = parse(text, layered=layered) if strict else scan(text)
    except (RepeatedId, Unshaped) as refused:
        msg = f'task {folder.name}: {refused}'
        raise type(refused)(msg) from None
    return Record(folder.name, folder, frontmatter(head), journal)

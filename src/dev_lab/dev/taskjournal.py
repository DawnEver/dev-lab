"""A TASK'S RECORD, READ: ``TASK.md`` frontmatter and the append-only ``JOURNAL.md`` grammar (user ruling 2026-11-23).

Pure reading, no writes: :mod:`dev_lab.dev.task` is the one writer. A journal line is
``- <YYYY-MM-DD> <tag>: <text>``, its tag one of ``opened``, ``progress``, ``handoff``, ``closed``, ``D<n>`` (a
decision), ``O<n> open`` / ``O<n> closed`` (an item) or ``Q<n> asked|presented|ruled|withdrawn`` (a question awaiting
a user ruling, :class:`Ask`, PROPOSED). Only ``D<n>``, ``O<n> open`` and ``Q<n> asked`` MINT an id. A decision may carry
DATA in one bracket after its id, ``D<n> [standing; supersedes D78:5, D278]``: ``standing`` makes it a standing order
(the broadcast body, :mod:`dev_lab.dev._task_broadcast`) and ``supersedes`` names the rows or items ``D<n>:<item>`` it
replaces (workflow design 4.1), or one question ``D<n>:<slug>:Q<n>`` a batch decision answered (PROPOSED). A
decision in the USER'S OWN WORDS carries the marker :data:`USER_RULING`, written only by :func:`ruled` from words
proven typed by the user (:func:`dev_lab.dev.taskproof.user_said`), which keeps them at the row's end
(:func:`words_of`). :func:`superseded` derives the latest replacement of every cited id and :func:`rulings` the topic
read; the supersede link is never parsed from prose.

THE LEDGER IS MERGED BY UNION (``.gitattributes``: ``JOURNAL.md merge=union``), so two machines' journals can mint
one id twice. :func:`scan` reads TOLERANTLY -- every repeat recorded with its 1-based line and the next free id of
its kind, the FIRST ``O<n> open`` staying the item -- and is what current-task resolution and the renumbering amend
read, so the remedy can run. :func:`parse` is STRICT: a repeat is refused by :class:`RepeatedId`, naming the id, the
line and its door (:func:`amend_door`).

A decision is CITED by its id and the clauses its text holds (``D171 (2) G1-G22``, ``D114 (2, 3)``): :data:`CITATION`,
:data:`CLAUSE` and :func:`clause_parts` are THE citation grammar -- a parenthetical comma list is split, an ascending
range of one prefix (``G1-G22``) is every item between its ends, a decision id is never a clause -- and
:func:`clauses` reads a whole decision text by it (the ledger index, ``python -m dev_lab.dev.task index``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Final

__all__ = [
    'CITATION',
    'CITED',
    'CLAUSE',
    'LINE',
    'QUESTION',
    'USER_RULING',
    'Ask',
    'Item',
    'Journal',
    'Record',
    'RepeatedId',
    'amend_door',
    'clause_parts',
    'clauses',
    'digest',
    'frontmatter',
    'parse',
    'record',
    'ruled',
    'rulings',
    'scan',
    'stems',
    'superseded',
    'words_of',
]

#: THE grammar of one journal line.
LINE: Final = re.compile(
    r'^- (\d{4}-\d{2}-\d{2}) (opened|progress|handoff|closed|D(\d+)(?: \[([^\]]+)\])?|O(\d+) (open|closed)'
    r'|Q\d+ (?:asked|presented|escalated|ruled|withdrawn)(?: \[[^\]]+\])?): (.*)$'
)
#: A question's tag (a :data:`LINE` tag): its number, its state and its bracket of DATA.
QUESTION: Final = re.compile(r'^Q(\d+) (asked|presented|escalated|ruled|withdrawn)(?: \[([^\]]+)\])?$')
#: The separator of a question's parts in its text: the question, ``why: ...`` and each ``(<letter>) <option>``.
_PART: Final = ' -- '
_OPTION: Final = re.compile(r'^\(([a-z])\) (.+)$')
#: One cited id in a ``supersedes`` mark: a decision ``D<n>``, one of its numbered items ``D<n>:<item>``, or one
#: question of a batch decision ``D<n>:<slug>:Q<n>`` (a SCOPED supersede, PROPOSED, c164207): only that item is
#: replaced and the rest of the row stands.
CITED: Final = re.compile(r'D(\d+)(?::(\d+|[a-z0-9][a-z0-9-]*:Q\d+))?')
#: A decision in the user's own words: ``(user) ...``, ``user: ...`` or ``USER RULING ...``, optionally behind its
#: own id, or a ``(user``/``(user,`` parenthesis inside the row's FIRST SENTENCE, e.g. a title's (``Vendor words out of
#: the case (user, 2026-11-28; ...``, #1872). The prefix stops at a sentence end, a colon or any quote, so a later
#: "(user" or one quoted from elsewhere never counts; this widens only WHERE the marker sits, never who writes it.
USER_RULING: Final = re.compile(
    r'^(D\d+\s+)?(?:[^(.:\n\'"`\u2018\u2019\u201c\u201d]*\()?user(?=[\s,):]|$)', re.IGNORECASE
)
#: Where a user ruling keeps the words that ruled it: the row's end.
_WORDS: Final = re.compile(r' -- user words: "(.*)"$')


#: A named item: ``G4``, ``B2-08``, ``W-b``, or a range ``G1-G22``; never a decision id.
_NAMED: Final = r'(?!D\d)(?:[A-Z]{1,2}\d+-[A-Z]{1,2}\d+|[A-Z]{1,2}\d+(?:-\d+)?|[A-Z]-[a-z])'
#: A range of one prefix, ``G1-G22``.
_RANGE: Final = re.compile(r'([A-Z]{1,2})(\d+)-\1(\d+)')
#: THE clause grammar of a citation: an innermost parenthetical (its comma list split) or a named item.
CLAUSE: Final = re.compile(rf'\(([^()]*)\)|({_NAMED})')
#: The same grammar over a whole decision text: a named item glued to no word or hyphen.
_TEXT_CLAUSE: Final = re.compile(rf'\(([^()]*)\)|\b({_NAMED})(?![\w-])')
#: A citation: a decision id, then its clauses (``D104 Q8``, ``D171 (2) G1-G22``, ``D114 (2, 3)``).
CITATION: Final = re.compile(rf'\b(D\d+)((?:\s*(?:\([^()]*\)|(?:{_NAMED})(?![\w-])))*)')


def clause_parts(inner: str, named: str) -> list[str]:
    """The clauses one :data:`CLAUSE` match holds: each non-empty part of a parenthetical comma list, or the item.

    An ascending range of one prefix (``G1-G22``) is every item between its ends; a mixed-prefix or descending one
    stays one item, as written.
    """
    if inner:
        return [part for part in (p.strip() for p in inner.split(',')) if part]
    m = _RANGE.fullmatch(named)
    if m is None or int(m[2]) >= int(m[3]):
        return [named]
    return [f'{m[1]}{k}' for k in range(int(m[2]), int(m[3]) + 1)]


def clauses(text: str) -> list[str]:
    """The clauses decision *text* holds as a citation names them, sorted and unique: ``(<part>)`` or a bare item."""
    return sorted(
        {f'({part})' if inner else part for inner, named in _TEXT_CLAUSE.findall(text)
         for part in clause_parts(inner, named)}
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class Item:
    """One open item ``O<n>``: its number, the date and text of its first ``open`` line, and whether it is open."""

    n: int
    date: str
    text: str
    open: bool


@dataclass(frozen=True, slots=True)
class Ask:
    """One question ``Q<n>`` awaiting a ruling, as its lines say: asked, then presented, then ruled or withdrawn.

    The ``asked`` line holds the DATA in its bracket (``at <UTC>; session <id>; kind <kind>; recommend <letter>;
    blocks <ref>, ...; frozen <path>, ...``) and the question, ``why: ...`` and the options ``(a) ...`` in its text,
    joined by `` -- ``. *kind* is as written (``''`` on a question filed before kinds); its route is
    :mod:`dev_lab.dev.taskasks`'s. An ``escalated`` line (a forum question a seat sends on to the user) keeps the
    state and sets *escalated* to its why. *closed_by* is the ``<slug>:D<n>`` that ruled it, or the withdrawal reason.
    """

    n: int
    date: str
    question: str
    options: tuple[str, ...] = ()
    recommend: str = ''
    asked_at: datetime | None = None
    session: str = ''
    blocks: tuple[str, ...] = ()
    frozen: tuple[str, ...] = ()
    why: str = ''
    state: str = 'asked'
    presented_at: datetime | None = None
    closed_by: str = ''
    kind: str = ''
    escalated: str = ''
    #: The decisions of the ledger that name it and leave it open (:func:`dev_lab.dev.taskroute.open_questions`).
    named: tuple[str, ...] = ()

    @property
    def open(self) -> bool:
        """Whether the question still awaits the user: asked or presented."""
        return self.state in {'asked', 'presented'}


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
    #: Each decision's ``blocks`` mark, the backlog items it holds back while it is live: ``{n: ('B7',)}``.
    blocks: dict[int, tuple[str, ...]] = field(default_factory=dict[int, tuple[str, ...]])
    #: The questions, in the order they were asked.
    asks: tuple[Ask, ...] = ()
    next_q: int = 1

    def next_free(self, kind: str) -> str:
        """The next free id of *kind* (``D``, ``O`` or ``Q``)."""
        return f'{kind}{ {"D": self.next_d, "O": self.next_o}.get(kind, self.next_q) }'


class RepeatedId(ValueError):
    """A journal mints one id twice (a union merge): any citation of it is ambiguous."""


def _read_marks(n: int, bracket: str, standing: set[int], cited: dict[str, dict[int, tuple[str, ...]]]) -> None:
    """Record decision *n*'s bracket marks: ``standing``, and the ids each key of *cited* (``supersedes``) names."""
    for mark in (part.strip() for part in bracket.split(';')):
        if mark == 'standing':
            standing.add(n)
        elif (table := cited.get(mark.partition(' ')[0])) is not None:
            table[n] = tuple(c.strip() for c in mark.partition(' ')[2].split(','))


def _stamp(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _asked(n: int, date: str, bracket: str, text: str) -> Ask:
    """Question *n* as its ``asked`` line holds it."""
    marks: dict[str, str] = {}
    for part in (p.strip() for p in bracket.split(';')):
        key, _, value = part.partition(' ')
        marks[key] = value
    question, *parts = text.split(_PART)
    options = tuple(m[2] for p in parts if (m := _OPTION.match(p)))
    why = next((p.removeprefix('why: ') for p in parts if p.startswith('why: ')), '')
    listed = {k: tuple(v.strip() for v in marks.get(k, '').split(',') if v.strip()) for k in ('blocks', 'frozen')}
    return Ask(n, date, question, options, marks.get('recommend', ''), _stamp(marks.get('at', '')),
               marks.get('session', ''), listed['blocks'], listed['frozen'], why,
               kind=marks.get('kind', ''))  # fmt: skip


def _minted(m: re.Match[str], tag: re.Match[str] | None) -> str | None:
    """The id line *m* mints (its question *tag*'s when it is one), else ``None``."""
    if tag is not None:
        return f'Q{tag[1]}' if tag[2] == 'asked' else None
    return f'D{m[3]}' if m[3] else f'O{m[5]}' if m[6] == 'open' else None


def _question(asks: dict[int, Ask], tag: re.Match[str], m: re.Match[str]) -> None:
    """Apply question line *m*: an ``asked`` line files it (the FIRST stays), a later state moves an open one."""
    n, state, bracket = int(tag[1]), tag[2], tag[3] or ''
    if state == 'asked':
        asks.setdefault(n, _asked(n, m[1], bracket, m[7]))
        return
    text = m[7]
    if (found := asks.get(n)) is None or not found.open:
        return
    if state == 'presented':
        asks[n] = replace(found, state=state, presented_at=_stamp(bracket.removeprefix('at ').strip()))
    elif state == 'escalated':
        asks[n] = replace(found, escalated=text)
    else:
        asks[n] = replace(found, state=state, closed_by=bracket if state == 'ruled' else text)


def scan(text: str) -> Journal:
    """Every journal line of *text*, read WITHOUT judging: repeats are recorded, never raised."""
    decisions: list[tuple[int, str, str]] = []
    cited: dict[str, dict[int, tuple[str, ...]]] = {'supersedes': {}, 'blocks': {}}
    standing: set[int] = set()
    items: dict[int, dict[str, object]] = {}
    asks: dict[int, Ask] = {}
    seen: set[str] = set()
    repeats: list[tuple[str, int]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if (m := LINE.match(line)) is None:
            continue
        tag = QUESTION.match(m[2])
        if (minted := _minted(m, tag)) is not None:
            if minted in seen:
                repeats.append((minted, number))
            seen.add(minted)
        if tag is not None:
            _question(asks, tag, m)
        elif m[3]:
            decisions.append((int(m[3]), m[1], m[7]))
            _read_marks(int(m[3]), m[4] or '', standing, cited)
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
        supersedes=cited['supersedes'],
        standing=frozenset(standing),
        blocks=cited['blocks'],
        asks=tuple(asks.values()),
        next_q=max(asks, default=0) + 1,
    )


def ruled(text: str, words: str, session: str, day: str) -> str:
    """Decision *text* as the user's ruling: ``(user, <day>, session <id>) <text> -- user words: "<words>"``."""
    return f'(user, {day}, session {session}) {_WORDS.sub("", text)} -- user words: "{words}"'


def words_of(text: str) -> str | None:
    """The user's words decision *text* keeps (:func:`ruled`), or ``None``."""
    return m[1] if (m := _WORDS.search(text)) else None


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
    scoped = ((c.split(':', 1)[1], m) for c, m in replaced.items() if c.startswith(f'D{n}:'))
    items = sorted(scoped, key=lambda im: (not im[0].isdigit(), int(im[0]) if im[0].isdigit() else 0, im[0]))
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


def digest(journal: Journal, *, limit: int = 8, width: int = 160) -> list[str]:
    """At most *limit* live rulings, one line of at most *width* characters each: standing ones, then the newest.

    A wholly superseded ruling is never listed; the SessionStart digest (:mod:`dev_lab.dev.taskmodules`) reads it.
    """
    replaced = superseded(journal)
    live = [d for d in journal.decisions if f'D{d[0]}' not in replaced]
    order = sorted(live, key=lambda d: (d[0] not in journal.standing, -d[0]))[:limit]
    lines = [f'D{n} ({date}): {text}' for n, date, text in order]
    return [line if len(line) <= width else line[: width - 3] + '...' for line in lines]


def amend_door(line: int, free: str, repeated: str) -> str:
    """The one remedy for a repeated id at *line*: renumber it to the next free id *free*."""
    return (
        f'python -m dev_lab.dev.task amend --line {line} "<line {line} with {repeated} renumbered to {free}>" '
        f'--reason "duplicate {repeated} after a union merge"'
    )


def parse(text: str) -> Journal:
    """:func:`scan`, STRICT: the first repeated id is refused naming it, its line and :func:`amend_door`."""
    journal = scan(text)
    if journal.repeats:
        repeated, line = journal.repeats[0]
        free = journal.next_free(repeated[0])
        msg = (
            f"the journal mints {repeated} again at line {line} (a union merge of two machines' journals), so a "
            f'citation of {repeated} is ambiguous.\nDoor: {amend_door(line, free, repeated)}'
        )
        raise RepeatedId(msg)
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


def record(folder: Path, *, strict: bool = True) -> Record | None:
    """The task at *folder* (``TASK.md`` + ``JOURNAL.md``), or ``None`` with no TASK.md; *strict* refuses repeats."""
    try:
        head = (folder / 'TASK.md').read_text(encoding='utf-8')
    except OSError:
        return None
    try:
        text = (folder / 'JOURNAL.md').read_text(encoding='utf-8')
    except OSError:
        text = ''
    try:
        journal = parse(text) if strict else scan(text)
    except RepeatedId as repeated:
        msg = f'task {folder.name}: {repeated}'
        raise RepeatedId(msg) from None
    return Record(folder.name, folder, frontmatter(head), journal)

"""WHERE A QUESTION GOES: each ask kind's route, forum-first or to the user (integrator D105 (1), D106 (2)).

:data:`KINDS` is the one routing table: a PROPOSED row or a method option goes FORUM-FIRST -- the seats settle it, and
past ``[asks] forum`` (default 48 h) the session that answers for its task decides it alone (user ruling 2026-12-31),
and it reaches the user only when a seat escalates it with a reason; a capability drop, a frozen receipt, an account
or a budget goes to the USER. :func:`route_of` reads a question's route
from its journal facts, so nothing is stored twice; a question filed before kinds is read
conservatively by :func:`kind_of` -- only a record proving a PROPOSED row or a method option goes to the forum,
everything else to the user -- its forum bound counted from :data:`COLLECTED`
(the day the forum collected them, D106 (2)). :func:`forum_rows` is the forum's batch, a section of the queue
index every seat reads (:func:`dev_lab.dev.taskindex.render_index`).

A QUESTION A LATER DECISION NAMES SHOWS NO RECOMMENDATION (:func:`recommended`): it is probably answered, only not
closed, and its old recommendation may be the opposite of the answer (measured 2026-12-23: 22 of 129 open questions).
The register that files and presents questions is
:mod:`dev_lab.dev.taskasks`.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal
from dev_lab.dev._task_record import ARCHIVE
from dev_lab.dev.forgethreads import declared_seconds
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_lab.dev.taskjournal import Ask

__all__ = [
    'CLOSE',
    'COLLECTED',
    'ESCALATE_DOOR',
    'FORUM',
    'FORUM_DEFAULT',
    'FORUM_MARK',
    'KINDS',
    'LETTERS',
    'ROUTES',
    'SETTLE',
    'TABLE',
    'UNCLASSIFIED',
    'USER',
    'age',
    'forum_bound',
    'forum_rows',
    'kind_of',
    'names',
    'open_questions',
    'recommended',
    'route_of',
    'routed',
    'since',
    'utc',
]

#: How a question an existing decision answers is closed.
CLOSE: Final = 'if it is the answer: task withdraw <slug>:Q<n> "answered by <slug>:D<n>"'
#: A question named in prose, with the word before it: a task's slug, or any other word.
_NAMED: Final = re.compile(r'(?:\b([a-z0-9]+(?:-[a-z0-9]+)*)[: ])?\bQ(\d+)\b')
#: The two routes a question takes.
FORUM: Final = 'forum'
USER: Final = 'user'
#: THE ROUTING TABLE (integrator D105 (1)): each ask kind and where it goes first.
KINDS: Final = {
    'proposed-row': FORUM,
    'method-option': FORUM,
    'capability-drop': USER,
    'frozen-receipt': USER,
    'account': USER,
    'budget': USER,
}
#: The kind read for a question filed before kinds that its record does not prove a forum kind: it goes to the user.
UNCLASSIFIED: Final = 'unclassified'
#: What marks a kindless question as the user's: an account, a push or publication, a budget, a grant or a drop.
_USER_WORDS: Final = re.compile(
    r'\b(?:push(?:es|ed|ing)?|accounts?|credentials?|tokens?|secrets?|budgets?|costs?|quotas?|core-hours?|grants?|'
    r'authori[sz]e|approve|consent|receipt|writeroots|hosts-config|drop(?:s|ped|ping)?|delete[sd]?|deleting|'
    r'discard(?:s|ed)?|retire[sd]?|retiring|remove[sd]?|removing)\b',
    re.IGNORECASE,
)
#: What marks a kindless question as a PROPOSED row: the word, a D267 citation, or a new verb, rule or term.
_PROPOSED_WORDS: Final = re.compile(r'\bPROPOSED\b|\bD267\b|\bnew (?:verb|rule|term|word|row|field|kind)s?\b')
#: The table as one line, said by every wall about a kind.
ROUTES: Final = '; '.join(
    f'{", ".join(k for k, r in KINDS.items() if r == route)} -> {route}' for route in (FORUM, USER)
)
#: The machine-file table holding the asks bounds (``alarm``, ``stale``, ``forum``).
TABLE: Final = 'asks'
#: ``[asks] forum``: how long a question waits for the seats before the session answering for its task decides alone.
FORUM_DEFAULT: Final = timedelta(hours=48)
#: When the forum collected every question filed before kinds (integrator D106 (2)); their forum bound counts from it.
COLLECTED: Final = datetime(2026, 12, 14, tzinfo=UTC)
#: How a seat sends a forum question on to the user.
ESCALATE_DOOR: Final = 'python -m dev_lab.dev.task escalate <slug>:Q<n> "<why the forum cannot settle it>"'
#: How the forum settles a forum-route question: a decision that opens ``(forum)``.
FORUM_MARK: Final = '(forum)'
SETTLE: Final = 'python -m dev_lab.dev.task --task <slug> decide "(forum) <ruling>" --answers <slug>:Q<n>'
#: An option's letters, in order.
LETTERS: Final = 'abcdefghijklmnopqrstuvwxyz'
_HOUR: Final = timedelta(hours=1)
#: An age past this is said in days.
_DAYS_PAST: Final = timedelta(hours=48)


def utc(now: datetime | None) -> datetime:
    """*now* (default: the clock) in UTC."""
    return (now or datetime.now(UTC)).astimezone(UTC)


def since(one: Ask) -> datetime:
    """When *one* was asked: its stamp, else its line's date."""
    return one.asked_at or datetime.fromisoformat(one.date).replace(tzinfo=UTC)


def age(span: timedelta) -> str:
    """*span* said in minutes, hours or days."""
    if span < _HOUR:
        return f'{max(int(span.total_seconds() // 60), 0)} min'
    return f'{span // _HOUR} h' if span < _DAYS_PAST else f'{span.days} d'


def kind_of(one: Ask) -> str:
    """*one*'s kind as filed, else as its record reads (:func:`_read_kind`)."""
    return one.kind or _read_kind(one)


def _read_kind(one: Ask) -> str:
    """The kind of a question filed before kinds, read CONSERVATIVELY: only a proven forum kind leaves the user.

    Frozen paths read ``frozen-receipt``; words of an account, a push, a budget or a drop (:data:`_USER_WORDS`) read
    :data:`UNCLASSIFIED`; then ``PROPOSED`` or a new verb, rule or term reads ``proposed-row``, several options
    ``method-option``; anything else :data:`UNCLASSIFIED`, which routes to the user.
    """
    text = ' -- '.join([one.question, one.why, *one.options])
    if one.frozen:
        return 'frozen-receipt'
    if _USER_WORDS.search(text):
        return UNCLASSIFIED
    if _PROPOSED_WORDS.search(text):
        return 'proposed-row'
    return 'method-option' if len(one.options) > 1 else UNCLASSIFIED


def forum_bound(table: Mapping[str, object] | None) -> timedelta:
    """``[asks] forum`` of *table* (default: the machine file's)."""
    held = dict(table) if table is not None else None
    return timedelta(seconds=declared_seconds(TABLE, 'forum', FORUM_DEFAULT.total_seconds(), held))


def route_of(one: Ask, at: datetime, bound: timedelta = FORUM_DEFAULT) -> tuple[str, str]:
    """Where *one* goes at *at* (:data:`FORUM` or :data:`USER`) and why: its kind, an escalation or the bound."""
    kind = kind_of(one)
    if one.escalated:
        return USER, f'kind {kind}, escalated: {one.escalated}'
    if KINDS.get(kind, USER) == USER:
        return USER, f'kind {kind}'
    start = since(one) if one.kind else max(since(one), COLLECTED)
    if at - start >= bound:
        return FORUM, f'kind {kind}, past {age(bound)}: the session answering for its task decides it alone'
    return FORUM, f'kind {kind}'


def routed(kind: str) -> str:
    """What a filed question of *kind* does next, said to the asker (every wall teaches)."""
    if KINDS[kind] == FORUM:
        return (
            f'[task] kind {kind} routes FORUM-FIRST: the queue index lists it for the seats, who settle it with '
            f'{SETTLE} or send it on with {ESCALATE_DOOR}; past [asks] forum the session answering for its task '
            'decides it alone'
        )
    return f'[task] kind {kind} routes to the USER: python -m dev_lab.dev.task present batches it'


def _records(root: Path) -> list[taskjournal.Record]:
    """Every open task of the ledger, read tolerantly."""
    folders = (d for d in sorted(root.iterdir()) if d.is_dir() and not d.name.startswith('.') and d.name != ARCHIVE)
    return [r for d in folders if (r := taskjournal.record(d, strict=False)) is not None and r.status == 'open']


def names(text: str, here: str, root: Path) -> frozenset[tuple[str, int]]:
    """The questions ``(slug, n)`` a decision *text* of task *here* names: ``<slug>:Q3``, ``<slug> Q3``, ``Q3``."""
    return frozenset((m[1] if m[1] and (root / m[1]).is_dir() else here, int(m[2])) for m in _NAMED.finditer(text))


def open_questions(root: Path, slug: str | None = None) -> list[tuple[str, Ask]]:
    """Every open question ``(slug, ask)`` of the ledger (or of *slug*), oldest first, each with who named it since."""
    records = _records(root)
    later: dict[tuple[str, int], list[tuple[str, str]]] = {}
    for r in records:
        for n, day, text in r.journal.decisions:
            for one in names(text, r.slug, root):
                later.setdefault(one, []).append((day, f'{r.slug}:D{n}'))
    found = [
        (r.slug, dataclasses.replace(a, named=tuple(d for day, d in later.get((r.slug, a.n), ()) if day >= a.date)))
        for r in records if slug in {None, r.slug} for a in r.journal.asks if a.open
    ]  # fmt: skip
    return sorted(found, key=lambda pair: (since(pair[1]), pair[0], pair[1].n))


def recommended(one: Ask) -> str:
    """*one*'s recommended option as ``(<letter>) <option>``, ``(none)`` without one or once a decision names it."""
    if one.named:
        return f'(none: {", ".join(one.named)} names it -- read that first; {CLOSE})'
    at = LETTERS.find(one.recommend) if one.recommend else -1
    return f'({one.recommend}) {one.options[at]}' if 0 <= at < len(one.options) else '(none)'


def forum_rows(
    root: Path | None = None, *, now: datetime | None = None, table: Mapping[str, object] | None = None
) -> tuple[str, ...]:
    """The forum's batch: ``<slug>:Q<n> (<kind>, asked <age> ago) <question> -- recommend ...``, oldest first.

    *root* defaults to the machine's ledger; ``()`` without one.
    """
    try:
        held = ledger() if root is None else root
        at, bound = utc(now), forum_bound(table)
        found = [(where, one) for where, one in open_questions(held) if route_of(one, at, bound)[0] == FORUM]
    except LookupError, OSError:
        return ()
    return tuple(
        f'{where}:Q{one.n} ({kind_of(one)}, asked {age(at - since(one))} ago) {one.question} '
        f'-- recommend {recommended(one)}'
        for where, one in found
    )


# ORIGINAL: 2026-12-14, ask kinds route forum-first or to the user (integrator D105, D106)
__provenance__ = ('original',)

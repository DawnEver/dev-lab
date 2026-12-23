"""PER-ROW freezing (user ruling v1-migration D401, 2026-12-01): a rows-mode path is judged row by row.

A ``[frozen]`` entry ``"<dir>" = { mode = "rows" }`` freezes no tree: each TOML row under it carries its own ruling
status. A row is a table header plus its key lines (comment-only and blank lines are free). It is RULED when its
header comment says ``RULED`` or it holds a non-empty ``decided_by`` -- a mixed annotation counts as RULED (fail
closed) -- and PROPOSED otherwise. Rows match by identity, never position: an array table's row by its ``id`` or
``name`` line, else by its content, so inserting a row moves no other (#2105). Changing or deleting a RULED row, and
promoting a row to RULED, need a ``User-Ruling: D<n>`` (or ``<task>/D<n>``) trailer citing a journal row in the
user's own words; a PROPOSED row may be added or changed by the chief designer, judged only by its parse. The user's
journaled ruling IS the consent.

The same row notion judges a sync merge of a whole-file pinned TOML file (:func:`union_problems`, user rulings D70
and D78): a merged file every row of which some parent's pinned blob already holds freezes nothing new.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

__all__ = [
    'DOOR',
    'MODE',
    'Citation',
    'changes',
    'citation_problems',
    'citations',
    'none_awaits',
    'parse_problem',
    'row_changes',
    'rows',
    'tables',
    'union_problems',
]

MODE: Final = 'rows'
DOOR: Final = (
    'cite `User-Ruling: D<n>` (bare on a pr/<task>/... branch, else `User-Ruling: <task>/D<n>`) in the commit '
    "message, where D<n> is the task journal row recording the user's own words ruling this change, written by "
    '`python -m dev_lab.dev.task decide "<ruling>" --reason "<their words>"` (or `task ratify D<n> --reason '
    '"<their words>" --session <id>`) -- every RULED-row edit counts, a moved evidence path included; folding a PR '
    'that already carries its trailer, `git merge` it (a row exactly as a parent holds it needs no second ruling), '
    'a squash or cherry-pick repeats its `User-Ruling` line (no ruling yet: '
    '`python -m dev_lab.dev.task ask "<question>" --kind frozen-receipt --option "<a>" --recommend a '
    '--frozen <path> --blocks <pr>`); a PROPOSED row needs none'
)
_HEADER: Final = re.compile(r'^\s*(\[\[?)\s*([^\]#]+?)\s*\]\]?\s*(#.*)?$')
_DECIDED: Final = re.compile(r'^\s*decided_by\s*=\s*(.*?)\s*(#.*)?$')
_IDENT: Final = re.compile(r'^\s*(?:id|name)\s*=')
_STRINGS: Final = re.compile(r'"(?:\\.|[^"\\])*"|\'[^\']*\'')
_TRAILER: Final = re.compile(r'^User-Ruling:\s*(?:([a-z0-9]+(?:-[a-z0-9]+)*)(?:@\S+)?/)?D(\d+)\s*$', re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Row:
    """One row: its significant lines and, when RULED, the annotation saying so (else ``''``)."""

    lines: tuple[str, ...]
    ruling: str


@dataclass(frozen=True, slots=True)
class Citation:
    """A ``User-Ruling`` trailer: the task slug it names (``None``: the branch's) and the decision number."""

    task: str | None
    n: int

    def __str__(self) -> str:
        return f'{self.task}/D{self.n}' if self.task else f'D{self.n}'


def _depth(line: str) -> int:
    bare = _STRINGS.sub('', line).split('#', 1)[0]
    return bare.count('[') + bare.count('{') - bare.count(']') - bare.count('}')


def rows(text: str) -> dict[str, Row]:
    """*text*'s rows by name (the header, ``#k`` from the second repeat of an array table; ``(top level)``)."""
    found: dict[str, tuple[list[str], list[str]]] = {}
    seen: dict[str, int] = {}
    name, depth = '(top level)', 0
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or (depth == 0 and line.lstrip().startswith('#')):
            continue
        if depth == 0 and (m := _HEADER.match(line)):
            key = re.sub(r'\s*\.\s*', '.', m[2])
            seen[key] = seen.get(key, 0) + 1
            name = f'[{key}]' if seen[key] == 1 else f'[{key}]#{seen[key]}'
            found[name] = ([line], [m[3].lstrip('# ')] if m[3] and 'RULED' in m[3] else [])
            continue
        lines, marks = found.setdefault(name, ([], []))
        lines.append(line)
        if depth == 0 and (d := _DECIDED.match(line)) and d[1].strip('"\'[] '):
            marks.append(f'decided_by = {d[1]}')
        depth = max(depth + _depth(line), 0)
    return {n: Row(tuple(lines), '; '.join(marks)) for n, (lines, marks) in found.items()}


def parse_problem(path: str, text: str) -> str | None:
    """Why *text* of rows-mode *path* does not parse as TOML; ``None`` when it does."""
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return f'{path} does not parse as TOML: {exc}'
    return None


def row_changes(path: str, old: str | None, new: str | None) -> list[str]:
    """The changes in *path* (``None``: absent) that need a user ruling, each naming its row and ruling."""
    return [need for need, _, _ in changes(path, old, new)]


def changes(path: str, old: str | None, new: str | None) -> list[tuple[str, str, str | None]]:
    """``(need, row key, new digest)`` of each change of *path* that needs the user's consent.

    The row key names the row for a receipt (:mod:`dev_lab.dev._frozen_receipts`): the table for a plain table, else
    the table plus the row's identity line (else its first key line); the digest is the sha256 of the row's new
    lines, ``None`` once deleted.
    """
    before, after = _by_table(rows(old or '')), _by_table(rows(new or ''))
    needs: list[tuple[str, str, str | None]] = []
    for table in sorted(before.keys() | after.keys()):
        olds = [r for r in before.get(table, []) if r.ruling]
        news = list(after.get(table, []))
        for row in [r for r in olds if r in news]:  # unchanged, wherever an insert moved it
            olds.remove(row)
            news.remove(row)
        for row in olds:
            twin = next((n for n in news if _identity(n) is not None and _identity(n) == _identity(row)), None)
            if twin is None and _identity(row) is None:
                twin = next((n for n in news if n.ruling and _identity(n) is None), None)
            if twin is not None:
                news.remove(twin)
            single = not row.lines[0].lstrip().startswith('[[') and table in after
            if twin is None and single and news:
                twin = news.pop(0)
            how = 'changed' if twin is not None or single else 'deleted'
            need = f'{path} {_label(table, row)} is RULED ({row.ruling}) and was {how}'
            needs.append((need, _key(table, row), _digest(twin)))
        needs += [
            (f'{path} {_label(table, r)} is promoted to RULED ({r.ruling})', _key(table, r), _digest(r))
            for r in news
            if r.ruling
        ]
    return needs


def _key(table: str, row: Row) -> str:
    return _label(table, row) if row.lines[0].lstrip().startswith('[[') else table


def _digest(row: Row | None) -> str | None:
    return None if row is None else hashlib.sha256('\n'.join(row.lines).encode('utf-8')).hexdigest()


def union_problems(path: str, merged: str | None, base: str | None, ours: str | None, theirs: str | None) -> list[str]:
    """Why *merged* is not a row-level union of receipted sides; empty when it is (user rulings D70, D78).

    *ours*, *theirs* and *base* are the texts each pinned blob holds (``None``: that side pins no blob), so a row in
    one of them is receipted on that side. A row (keyed by :func:`changes`' key, a repeat counted ``#n``) is admitted
    when its merged lines equal that row on one side or at the base, and no row changed differently on both sides.
    Comment-only and blank lines are no row, so they differ freely. Each refusal names the row. *merged* ``None``
    (no merged text could be read) judges the conflicts alone.
    """
    sides = {name: _keyed(text or '') for name, text in (('base', base), ('HEAD', ours), ('MERGE_HEAD', theirs))}
    result = _keyed(merged) if merged is not None else {}
    problems: list[str] = []
    for key in sorted(result.keys() | {k for side in sides.values() for k in side}):
        old, head, other = (sides[n].get(key) for n in ('base', 'HEAD', 'MERGE_HEAD'))
        now = result.get(key)
        if head not in {old, other} and other != old:
            problems.append(
                f'{path} row {key}: HEAD and MERGE_HEAD each changed it from the base, differently -- a true conflict'
            )
        elif merged is not None and now not in {old, head, other}:
            how = 'its absence' if now is None else 'its merged lines'
            problems.append(f'{path} row {key}: receipted on neither side -- {how} is in no parent`s pinned blob')
    return problems


def _keyed(text: str) -> dict[str, Row]:
    """*text*'s rows by union key: :func:`changes`' row key, a repeat of one key numbered ``#2``, ``#3`` ..."""
    found: dict[str, Row] = {}
    seen: dict[str, int] = {}
    for table, listed in tables(text).items():
        for row in listed:
            key = _key(table, row)
            seen[key] = seen.get(key, 0) + 1
            found[key if seen[key] == 1 else f'{key} #{seen[key]}'] = row
    return found


def tables(text: str) -> dict[str, list[Row]]:
    """*text*'s rows by table (see :func:`rows`), an array table's repeats together in order."""
    return _by_table(rows(text))


def _by_table(found: dict[str, Row]) -> dict[str, list[Row]]:
    """*found*'s rows by table, an array table's repeats together in order: a row matches by identity, not index."""
    tables: dict[str, list[Row]] = {}
    for name, row in found.items():
        tables.setdefault(name.split('#', 1)[0] if name.startswith('[') else name, []).append(row)
    return tables


def _identity(row: Row) -> str | None:
    """*row*'s declared identity, its ``id`` or ``name`` key line; ``None`` when it declares none (its content is)."""
    return next((line.strip() for line in row.lines[1:] if _IDENT.match(line)), None)


def _label(table: str, row: Row) -> str:
    """How a refusal names *row*: its table plus its identity, else its first key line."""
    return f'{table} {_identity(row) or next(iter(row.lines[1:]), "")}'.rstrip()


def citations(messages: Iterable[str]) -> list[Citation]:
    """Every ``User-Ruling`` trailer in *messages*, in order."""
    return [Citation(m[1], int(m[2])) for text in messages for m in _TRAILER.finditer(text)]


def citation_problems(
    cites: Iterable[Citation], branch_task: str | None, journal: Callable[[str], str], *, stale: str | None = None
) -> list[str]:
    """Why each citation is not a user ruling: *journal* reads a task slug's journal text (OSError: none).

    *stale*: why the ledger *journal* reads may lag its origin (:func:`dev_lab.dev.taskpublish.refresh`), named
    wherever a cited row is not found, so a ruling landed upstream is never reported missing without it.
    """
    from dev_lab.dev.taskjournal import USER_RULING, scan  # noqa: PLC0415 -- only a citing commit pays for the journal

    problems: list[str] = []
    for cite in cites:
        slug = cite.task or branch_task
        if slug is None:
            problems.append(f'User-Ruling: {cite} names no task off a pr/<task>/... branch: cite <task>/D{cite.n}')
            continue
        try:
            decisions = {n: text for n, _, text in scan(journal(slug)).decisions}
        except OSError as exc:
            problems.append(f'User-Ruling: {cite} -- the journal of task {slug} cannot be read: {exc}')
            continue
        if cite.n not in decisions:
            problems.append(
                f'User-Ruling: {cite} -- task {slug} records no decision D{cite.n}: journal the user words '
                'first, or cite another task as `User-Ruling: <task>/D<n>`' + (f'; but {stale}' if stale else '')
            )
        elif not USER_RULING.match(decisions[cite.n]):
            said = decisions[cite.n][:80]
            problems.append(
                f'User-Ruling: {cite} is not a user ruling: {slug} D{cite.n} reads "{said}" -- a user ruling opens '
                '`(user ...)`, `user:` or `USER RULING`, or holds an unquoted `(user` / `(user,` in its first '
                "sentence, and that marker is written only from the user's own words proven typed in a session's "
                'transcript: the user states it in this session and '
                '`python -m dev_lab.dev.task decide "<ruling>" --reason "<their words>"` marks '
                f'a new row, or `python -m dev_lab.dev.task --task {slug} ratify D{cite.n} --reason "<their words>" '
                '--session <the session they typed it in>` marks this one'
            )
    return problems


def none_awaits(picked: list[str] | None, commit_problems: list[str]) -> str:
    """Why ``frozen request`` found no row awaiting consent, and what ``frozen commit`` requires instead.

    A rows-mode row needs consent only when RULED and changed, deleted or promoted: an ADDED (PROPOSED) row needs
    none, so a change that only adds rows has nothing to request. *commit_problems*: what ``frozen commit`` names
    for the staged index -- a whole-file pin that moved is requested by its own path.
    """
    among = f' among {picked}' if picked else ''
    said = (
        f'no changed frozen row awaits consent{among} -- a row needs consent only when it is RULED and was changed, '
        'deleted or promoted to RULED; an ADDED (PROPOSED) row needs none, so a change that only adds rows has '
        'nothing to request'
    )
    if not commit_problems:
        return f'{said}; frozen commit admits the staged index as it stands'
    return (
        f'{said}; frozen commit requires instead: {"; ".join(commit_problems)} -- request those with '
        '`python -m dev_lab.dev.frozen request --row <that path>` (or without --row for every one)'
    )

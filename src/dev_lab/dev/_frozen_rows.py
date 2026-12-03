"""PER-ROW freezing (user ruling v1-migration D401, 2026-12-01): a rows-mode path is judged row by row.

A ``[frozen]`` entry ``"<dir>" = { mode = "rows" }`` freezes no tree: each TOML row under it carries its own ruling
status. A row is a table header plus its key lines (comment-only and blank lines are free). It is RULED when its
header comment says ``RULED`` or it holds a non-empty ``decided_by`` -- a mixed annotation counts as RULED (fail
closed) -- and PROPOSED otherwise. Changing or deleting a RULED row, and promoting a row to RULED, need a
``User-Ruling: D<n>`` (or ``<task>/D<n>``) trailer citing a journal row in the user's own words; a PROPOSED row may
be added or changed by the chief designer, judged only by its parse. The user's journaled ruling IS the consent.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

__all__ = ['DOOR', 'MODE', 'Citation', 'citation_problems', 'citations', 'parse_problem', 'row_changes', 'rows']

MODE: Final = 'rows'
DOOR: Final = (
    'cite `User-Ruling: D<n>` (bare on a pr/<task>/... branch, else `User-Ruling: <task>/D<n>`) in the commit '
    "message, where D<n> is the task journal row recording the user's own words ruling this change; a PROPOSED row "
    'needs none'
)
_HEADER: Final = re.compile(r'^\s*(\[\[?)\s*([^\]#]+?)\s*\]\]?\s*(#.*)?$')
_DECIDED: Final = re.compile(r'^\s*decided_by\s*=\s*(.*?)\s*(#.*)?$')
_STRINGS: Final = re.compile(r'"(?:\\.|[^"\\])*"|\'[^\']*\'')
_TRAILER: Final = re.compile(r'^User-Ruling:\s*(?:([a-z0-9]+(?:-[a-z0-9]+)*)(?:@\S+)?/)?D(\d+)\s*$', re.MULTILINE)
#: A journal row in the user's own words: ``(user) ...``, ``user: ...``, optionally behind its own id, or a title whose
#: first parenthesis opens ``(user`` (``Vendor words out of the case (user, 2026-11-28; ...``, #1872).
_USER: Final = re.compile(r'^(D\d+\s+)?(?:[^(.:\n]*\()?user\b', re.IGNORECASE)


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
    before, after = rows(old or ''), rows(new or '')
    needs: list[str] = []
    for name, row in before.items():
        if row.ruling and (name not in after or after[name].lines != row.lines):
            how = 'deleted' if name not in after else 'changed'
            needs.append(f'{path} {name} is RULED ({row.ruling}) and was {how}')
    for name, row in after.items():
        if row.ruling and not (name in before and before[name].ruling):
            needs.append(f'{path} {name} is promoted to RULED ({row.ruling})')
    return needs


def citations(messages: Iterable[str]) -> list[Citation]:
    """Every ``User-Ruling`` trailer in *messages*, in order."""
    return [Citation(m[1], int(m[2])) for text in messages for m in _TRAILER.finditer(text)]


def citation_problems(cites: Iterable[Citation], branch_task: str | None, journal: Callable[[str], str]) -> list[str]:
    """Why each citation is not a user ruling: *journal* reads a task slug's journal text (OSError: none)."""
    from dev_lab.dev.taskjournal import scan  # noqa: PLC0415 -- only a citing commit pays for the journal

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
                'first (or fetch the ledger if it landed upstream), or cite another task as `User-Ruling: <task>/D<n>`'
            )
        elif not _USER.match(decisions[cite.n]):
            said = decisions[cite.n][:80]
            problems.append(
                f'User-Ruling: {cite} is not a user ruling: {slug} D{cite.n} reads "{said}" -- cite a journal row in '
                "the user's own words (opening `(user ...)`, `user:` or `USER RULING`, or a title followed by "
                '`(user ...`) as `User-Ruling: D<n>` on a pr/<task>/... branch or `User-Ruling: <task>/D<n>` anywhere'
            )
    return problems

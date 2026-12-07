"""AUTO-LAND ON REVIEW (PROPOSED, D267/D384; OFF until the user's receipt): the gates a PR head lands on unattended.

The rule: a review ``LAND``, and a compile check where one is owed, land the PR automatically; the integrator handles
only exceptions. This module is the pure JUDGE -- the board-comment grammar (:func:`lines`), who may post
(:class:`Roster`, declared in the host file's ``[ops.breakglass.autoland]``, never hard-coded) and the gate table
(:func:`judge`). The break-glass host's tick (:meth:`dev_lab.ops.breakglass.Server.tick`) gathers the
:class:`Evidence` and merges; the design and the gate table are ``docs-src/dev/integration.md`` "Auto-land on
review".

Grammar, each a line of its own (leading spaces allowed), ``<sha>`` 7-40 hex matched as a prefix of the head::

    LAND <sha>
    CC <sha>: pass|fail
    FIX <sha>: <finding>

User rulings 2026-12-07: a ``LAND`` or ``CC`` counts only when the comment's FORGE LOGIN is one the roster declares
for the seat its stamp names (:func:`dev_lab.dev.forgestamp.seat_of`) -- the stamp alone never counts -- and never
from the PR author's seat or login; a ``FIX`` counts from anyone. The tests gate (gate 7) is on by default and may be
switched off per repo (``require_tests``); the manual break-glass wave stays the door for a head whose tests cannot
run at all.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast

from dev_lab.dev.forgestamp import seat_of

__all__ = [
    'CC',
    'COMPILE_PATHS',
    'CONFLICT',
    'FIX',
    'FROZEN',
    'HEAD',
    'LAND',
    'TESTS',
    'Evidence',
    'Line',
    'Missing',
    'Roster',
    'judge',
    'lines',
    'touches',
    'tree_judge_owed',
]

LAND: Final = 'LAND'
CC: Final = 'CC'
HEAD: Final = 'HEAD'
CONFLICT: Final = 'CONFLICT'
FROZEN: Final = 'FROZEN'
FIX: Final = 'FIX'
TESTS: Final = 'TESTS'

#: What owes a compile check unless the host declares otherwise: a directory prefix (``/``-ended) or a glob.
COMPILE_PATHS: Final = ('rust/', '*.rs', 'Cargo.toml', 'Cargo.lock')

_SHA: Final = r'(?P<sha>[0-9a-f]{7,40})\b'
_GRAMMAR: Final = (
    ('land', re.compile(rf'^\s*LAND\s+{_SHA}')),
    ('cc', re.compile(rf'^\s*CC\s+{_SHA}\s*:\s*(?P<verdict>pass|fail)\b', re.IGNORECASE)),
    ('fix', re.compile(rf'^\s*FIX\s+{_SHA}\s*:')),
)
_KEYS: Final = frozenset({'enabled', 'reviewers', 'compile_check', 'compile_paths', 'logins', 'require_tests', 'repos'})
#: The keys a ``[ops.breakglass.autoland.repos."<host>/<owner>/<repo>"]`` row may override.
_REPO_KEYS: Final = frozenset({'require_tests'})


def _table(value: object, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        msg = f'{where} must be a table'
        raise TypeError(msg)
    return cast('Mapping[str, Any]', value)


@dataclass(frozen=True)
class Roster:
    """Who may post, and what the gates ask.

    The seats whose ``LAND`` and ``CC`` count, each seat's forge logins, what owes a ``CC``, whether the tests
    gate holds (per repo), and the switch.
    """

    enabled: bool = False
    reviewers: frozenset[str] = frozenset()
    compile_check: frozenset[str] = frozenset()
    compile_paths: tuple[str, ...] = COMPILE_PATHS
    logins: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    require_tests: bool = True
    #: ``<host>/<owner>/<repo>`` -> its ``require_tests`` override.
    repos: Mapping[str, bool] = field(default_factory=dict[str, bool])

    @classmethod
    def from_table(cls, table: Mapping[str, Any]) -> Roster:
        """The ``[ops.breakglass.autoland]`` table, absent or empty OFF.

        Refuses an unknown key, or a seat no login
        binds.
        """
        if unknown := sorted(set(table) - _KEYS):
            msg = f'[ops.breakglass.autoland] has unknown keys {unknown}; known: {sorted(_KEYS)}'
            raise ValueError(msg)
        repos: dict[str, bool] = {}
        for repo, row in _table(table.get('repos', {}), '[ops.breakglass.autoland.repos]').items():
            row_ = _table(row, f'[ops.breakglass.autoland.repos."{repo}"]')
            if unknown := sorted(set(row_) - _REPO_KEYS):
                msg = (
                    f'[ops.breakglass.autoland.repos."{repo}"] has unknown keys {unknown}; known: {sorted(_REPO_KEYS)}'
                )
                raise ValueError(msg)
            if 'require_tests' in row_:
                repos[repo] = bool(row_['require_tests'])
        logins = {seat: tuple(names) for seat, names in _table(table.get('logins', {}), 'logins').items()}
        roster = cls(
            enabled=bool(table.get('enabled', False)),
            reviewers=frozenset(table.get('reviewers', ())),
            compile_check=frozenset(table.get('compile_check', ())),
            compile_paths=tuple(table.get('compile_paths', COMPILE_PATHS)),
            logins=logins,
            require_tests=bool(table.get('require_tests', True)),
            repos=repos,
        )
        if roster.enabled and not roster.reviewers:
            msg = '[ops.breakglass.autoland] is enabled but declares no reviewers: no LAND could ever count'
            raise ValueError(msg)
        if roster.enabled and (
            unbound := sorted(s for s in roster.reviewers | roster.compile_check if not logins.get(s))
        ):
            msg = (f'[ops.breakglass.autoland] logins binds no forge login to seat(s) {unbound}: the stamp alone never '
                   'counts (user ruling 2026-12-07); add `logins = { "<seat>" = ["<login>"] }`')  # fmt: skip
            raise ValueError(msg)
        return roster

    def requires_tests(self, repo: str) -> bool:
        """Whether gate 7 (tests) holds for *repo* (``<host>/<owner>/<repo>``): its override, else the default."""
        return self.repos.get(repo, self.require_tests)

    def bound(self, line: Line, seats: frozenset[str]) -> bool:
        """Whether *line*'s stamp seat is one of *seats* AND its forge login is one the roster declares for it."""
        return line.seat in seats and line.login in self.logins.get(line.seat, ())


@dataclass(frozen=True)
class Line:
    """One verdict line.

    Its kind (``land``, ``cc`` or ``fix``), sha, stamp seat, the comment's forge login, its order
    and ``pass``/``fail`` for a cc.
    """

    kind: str
    sha: str
    seat: str
    login: str
    order: int
    verdict: str = ''


def lines(body: str, *, order: int, login: str) -> list[Line]:
    """Every verdict line of one comment *body* (forge-wide id *order*, written by forge *login*), in reading order."""
    seat = seat_of(body)
    found: list[Line] = []
    for text in body.splitlines():
        for kind, pattern in _GRAMMAR:
            if hit := pattern.match(text):
                verdict = (hit.groupdict().get('verdict') or '').lower()
                found.append(Line(kind, hit.group('sha'), seat, login, order, verdict))
    return found


@dataclass(frozen=True)
class Evidence:
    """What the tick read of one PR.

    *author* is the seat of the stamp opening the PR body, *author_login* the forge login that opened it; *comments*
    are ``(id, login, body)`` from the PR thread and every board issue. *conflict*, *frozen* and *tests* are ``''`` /
    empty when they pass, else their cause; the tree's two are judged only once the comment gates pass
    (:func:`tree_judge_owed`), and *tests* only where the roster requires it.
    """

    pr: int
    head: str
    author: str
    author_login: str
    paths: tuple[str, ...]
    comments: Sequence[tuple[int, str, str]]
    conflict: str = ''
    frozen: Sequence[str] = field(default_factory=tuple)
    tests: str = ''


@dataclass(frozen=True)
class Missing:
    """One gate that holds the head, and why."""

    gate: str
    why: str


def touches(paths: Sequence[str], declared: Sequence[str]) -> bool:
    """Whether any of *paths* is under a ``/``-ended prefix of *declared*, or matches one of its globs."""

    def hit(path: str, one: str) -> bool:
        if one.endswith('/'):
            return path.startswith(one)
        return fnmatch.fnmatch(path, one) or fnmatch.fnmatch(path.rsplit('/', 1)[-1], one)

    return any(hit(path, one) for path in paths for one in declared)


def _at(line: Line, head: str) -> bool:
    return head.startswith(line.sha)


def _comment_gates(found: Evidence, roster: Roster) -> list[Missing]:
    parsed = sorted(
        (one for i, login, body in found.comments for one in lines(body, order=i, login=login)),
        key=lambda one: one.order,
    )
    missing: list[Missing] = []
    lands = [one for one in parsed if one.kind == 'land' and roster.bound(one, roster.reviewers)]
    if not found.author:
        missing.append(Missing(LAND, 'the PR body carries no provenance stamp: its author seat cannot be told'))
    elif not (counted := [one for one in lands if one.seat != found.author and one.login != found.author_login]):
        own = ' (the author`s own LAND never counts)' if lands else ''
        missing.append(Missing(LAND, f'no LAND by a declared reviewer seat, from its declared forge login, other than '
                                     f'the author {found.author}{own}'))  # fmt: skip
    elif not any(_at(one, found.head) for one in counted):
        missing.append(Missing(HEAD, f'LAND names {counted[-1].sha[:12]}, the head is {found.head[:12]}'))
    if touches(found.paths, roster.compile_paths):
        latest = {one.seat: one for one in parsed
                  if one.kind == 'cc' and roster.bound(one, roster.compile_check) and _at(one, found.head)}  # fmt: skip
        if not any(one.verdict == 'pass' for one in latest.values()):
            missing.append(Missing(CC, f'the head touches a compile path and carries no `CC {found.head[:12]}: pass` '
                                       'from a declared compile-check seat at its declared login'))  # fmt: skip
    if fixes := [one for one in parsed if one.kind == 'fix' and _at(one, found.head)]:
        missing.append(Missing(FIX, f'{len(fixes)} FIX line(s) name {found.head[:12]} (by {fixes[-1].login or "?"})'))
    return missing


def tree_judge_owed(found: Evidence, roster: Roster) -> bool:
    """Whether the comment gates all pass, so the tree's judges (conflict, frozen) are worth a clone."""
    return not _comment_gates(found, roster)


def judge(found: Evidence, roster: Roster) -> list[Missing]:
    """Every gate holding *found*'s head, in table order; empty: it lands."""
    missing = _comment_gates(found, roster)
    if found.conflict:
        missing.append(Missing(CONFLICT, found.conflict))
    if found.frozen:
        missing.append(Missing(FROZEN, '; '.join(found.frozen)))
    if found.tests:
        missing.append(Missing(TESTS, found.tests))
    return missing


# ORIGINAL: 2026-12-07, auto-land on review (PROPOSED): LAND (+ CC for Rust) lands; the integrator handles exceptions
__provenance__ = ('original',)

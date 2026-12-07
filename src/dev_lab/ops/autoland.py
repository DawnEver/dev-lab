"""AUTO-LAND ON REVIEW (PROPOSED, D267/D384; OFF until the user's receipt): the gates a PR head lands on unattended.

The rule: a review ``LAND``, and a compile check where one is owed, land the PR automatically; the integrator handles
only exceptions. This module is the pure JUDGE -- the board-comment grammar (:func:`lines`), who may post
(:class:`Roster`, declared in the host file's ``[ops.breakglass.autoland]``, never hard-coded) and the gate table
(:func:`judge`). The break-glass host's tick (:meth:`dev_lab.ops.breakglass.Server.tick`) gathers the
:class:`Evidence` and merges; the design and the gate table are ``docs-src/dev/integration.md`` "Auto-land on
review".

Grammar, each a line of its own (leading spaces allowed), its seat the provenance stamp opening the comment
(:func:`dev_lab.dev.forgestamp.seat_of`), ``<sha>`` 7-40 hex matched as a prefix of the head::

    LAND <sha>
    CC <sha>: pass|fail
    FIX <sha>: <finding>
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from dev_lab.dev.forgestamp import seat_of

__all__ = [
    'CC',
    'COMPILE_PATHS',
    'CONFLICT',
    'FIX',
    'FROZEN',
    'HEAD',
    'LAND',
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

#: What owes a compile check unless the host declares otherwise: a directory prefix (``/``-ended) or a glob.
COMPILE_PATHS: Final = ('rust/', '*.rs', 'Cargo.toml', 'Cargo.lock')

_SHA: Final = r'(?P<sha>[0-9a-f]{7,40})\b'
_GRAMMAR: Final = (
    ('land', re.compile(rf'^\s*LAND\s+{_SHA}')),
    ('cc', re.compile(rf'^\s*CC\s+{_SHA}\s*:\s*(?P<verdict>pass|fail)\b', re.IGNORECASE)),
    ('fix', re.compile(rf'^\s*FIX\s+{_SHA}\s*:')),
)
_KEYS: Final = frozenset({'enabled', 'reviewers', 'compile_check', 'compile_paths'})


@dataclass(frozen=True)
class Roster:
    """Who may post: the seats whose ``LAND`` and ``CC`` count, what owes a ``CC``, and the switch."""

    enabled: bool = False
    reviewers: frozenset[str] = frozenset()
    compile_check: frozenset[str] = frozenset()
    compile_paths: tuple[str, ...] = COMPILE_PATHS

    @classmethod
    def from_table(cls, table: Mapping[str, Any]) -> Roster:
        """The ``[ops.breakglass.autoland]`` table, absent or empty OFF; refuses an unknown key or an empty roster."""
        if unknown := sorted(set(table) - _KEYS):
            msg = f'[ops.breakglass.autoland] has unknown keys {unknown}; known: {sorted(_KEYS)}'
            raise ValueError(msg)
        roster = cls(
            enabled=bool(table.get('enabled', False)),
            reviewers=frozenset(table.get('reviewers', ())),
            compile_check=frozenset(table.get('compile_check', ())),
            compile_paths=tuple(table.get('compile_paths', COMPILE_PATHS)),
        )
        if roster.enabled and not roster.reviewers:
            msg = '[ops.breakglass.autoland] is enabled but declares no reviewers: no LAND could ever count'
            raise ValueError(msg)
        return roster


@dataclass(frozen=True)
class Line:
    """One verdict line: ``land``, ``cc`` or ``fix``, the sha it names, its seat, ``pass``/``fail`` for a cc."""

    kind: str
    sha: str
    seat: str
    order: int
    verdict: str = ''


def lines(body: str, *, order: int) -> list[Line]:
    """Every verdict line of one comment *body* (forge-wide id *order*), in reading order."""
    seat = seat_of(body)
    found: list[Line] = []
    for text in body.splitlines():
        for kind, pattern in _GRAMMAR:
            if hit := pattern.match(text):
                verdict = (hit.groupdict().get('verdict') or '').lower()
                found.append(Line(kind, hit.group('sha'), seat, order, verdict))
    return found


@dataclass(frozen=True)
class Evidence:
    """What the tick read of one PR: its head, author seat, changed paths, board comments and the tree's judges.

    *comments* are ``(id, body)`` from the PR thread and every board issue. *conflict* is ``''`` when the head merges
    cleanly into the integration tip, else the cause; *frozen* the unreceipted frozen changes. Both are judged only
    once the comment gates pass (:func:`tree_judge_owed`): a clone per PR per tick is not free.
    """

    pr: int
    head: str
    author: str
    paths: tuple[str, ...]
    comments: Sequence[tuple[int, str]]
    conflict: str = ''
    frozen: Sequence[str] = field(default_factory=tuple)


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
    parsed = sorted((one for i, body in found.comments for one in lines(body, order=i)), key=lambda one: one.order)
    missing: list[Missing] = []
    lands = [one for one in parsed if one.kind == 'land' and one.seat in roster.reviewers]
    if not found.author:
        missing.append(Missing(LAND, 'the PR body carries no provenance stamp: its author seat cannot be told'))
    elif not (counted := [one for one in lands if one.seat != found.author]):
        own = " (the author seat's own LAND never counts)" if lands else ''
        missing.append(Missing(LAND, f'no LAND by a declared reviewer seat other than the author {found.author}{own}'))
    elif not any(_at(one, found.head) for one in counted):
        missing.append(Missing(HEAD, f'LAND names {counted[-1].sha[:12]}, the head is {found.head[:12]}'))
    if touches(found.paths, roster.compile_paths):
        latest = {one.seat: one for one in parsed
                  if one.kind == 'cc' and one.seat in roster.compile_check and _at(one, found.head)}  # fmt: skip
        if not any(one.verdict == 'pass' for one in latest.values()):
            missing.append(Missing(CC, f'the head touches a compile path and carries no `CC {found.head[:12]}: pass` '
                                       'from a declared compile-check seat'))  # fmt: skip
    if fixes := [one for one in parsed if one.kind == 'fix' and _at(one, found.head)]:
        missing.append(Missing(FIX, f'{len(fixes)} FIX line(s) name {found.head[:12]} (seat {fixes[-1].seat or "?"})'))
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
    return missing


# ORIGINAL: 2026-12-07, auto-land on review (PROPOSED): LAND (+ CC for Rust) lands; the integrator handles exceptions
__provenance__ = ('original',)

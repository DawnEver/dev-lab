"""THE UNION CHECK'S DECISION, pure: ONE check on the merged union of admissible heads, bisection names the culprit.

The union is a CHAIN (:class:`Candidate`): rider *k* merged onto the commit holding riders ``0..k-1``, so every
prefix is already a commit and bisecting builds nothing -- halving the suspects checks the chain commit at the middle
of them. The culprit is the FIRST rider whose merge brings a NEW red: two heads green alone whose union fails
(dev-lab #1368) name the later one, with the line its red chain commit failed on.

INTEGRATION MAY BE RED (RED-INTEGRATION-MERGES): a red part some rider puts ON RECORD (``Red-On-Record:``), or one
the base already stands red on, is not new, so it refuses nobody. Landing stays the forge's server-side merge alone
(user ruling 2026-12-02): this module decides, it never lands; the wall the merge decision asks is
:func:`dev_lab.dev._mergetrain_check.union_walls`.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Final, Literal

__all__ = ['GREEN', 'RED', 'UNDECIDED', 'Candidate', 'Check', 'Rider', 'Union', 'Verdict', 'judge_union']

GREEN: Final = 'green'
RED: Final = 'red'
UNDECIDED: Final = 'undecided'


@dataclass(frozen=True)
class Rider:
    """One admissible PR head in the union."""

    number: int
    branch: str
    head: str


@dataclass(frozen=True)
class Verdict:
    """What the check said of one commit: green, red with the failing *line* and red *parts*, or undecided."""

    state: Literal['green', 'red', 'undecided']
    line: str = ''
    #: The ``tests/<part>`` contexts a red names -- what a ``Red-On-Record:`` line can put on record.
    parts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Candidate:
    """The riders merged in order onto *base*: ``chain[k]`` holds ``merged[0..k]``; riders a real conflict kept out."""

    base: str
    merged: tuple[Rider, ...] = ()
    chain: tuple[str, ...] = ()
    #: Each rider left out and the paths it conflicts on with the chain before it.
    conflicted: tuple[tuple[Rider, tuple[str, ...]], ...] = ()

    @property
    def tip(self) -> str:
        """The union commit: the last of the chain, the base when nothing merged."""
        return self.chain[-1] if self.chain else self.base


#: Judges one commit holding *riders* on the base.
Check = Callable[[str, Sequence[Rider]], Verdict]


@dataclass(frozen=True)
class Union:
    """What one union check decided."""

    candidate: Candidate
    verdict: Verdict
    #: The red parts neither on any rider's record nor standing red at the base: what refuses.
    new: tuple[str, ...] = ()
    #: The rider whose merge first brings a :attr:`new` red, and the line its chain commit failed on.
    culprit: tuple[Rider, str] | None = None
    #: How many commits were checked (1 for a green union; + the base and ~log2 N for a bisected one).
    checks: int = 0


def judge_union(candidate: Candidate, check: Check, *, recorded: Collection[str]) -> Union:
    """Check *candidate*'s tip ONCE; a red with a part neither *recorded* nor the base's is bisected to its culprit."""
    if not candidate.merged:
        return Union(candidate, Verdict(GREEN))
    verdict = check(candidate.tip, candidate.merged)
    unrecorded = tuple(part for part in verdict.parts if part not in recorded)
    if verdict.state != RED or not unrecorded:
        return Union(candidate, verdict, checks=1)
    base = check(candidate.base, ())
    if base.state == UNDECIDED:
        return Union(candidate, Verdict(UNDECIDED, f'the base: {base.line}'), checks=2)
    new = tuple(part for part in unrecorded if base.state != RED or part not in base.parts)
    if not new:
        return Union(candidate, verdict, checks=2)
    found, line, checks = _bisect(candidate, verdict.line, check, set(new))
    if found is None:
        return Union(candidate, Verdict(UNDECIDED, line), new=new, checks=2 + checks)
    return Union(candidate, verdict, new=new, culprit=(found, line), checks=2 + checks)


def _bisect(candidate: Candidate, line: str, check: Check, new: set[str]) -> tuple[Rider | None, str, int]:
    """The first rider whose chain commit is red on a *new* part, the line it failed on, and the checks spent.

    Invariant: the commit before ``low`` carries none of *new* (the base, or a checked one) and ``chain[high]`` does,
    with *line*. ``None`` when a check in between is undecided.
    """
    low, high, checks = 0, len(candidate.merged) - 1, 0
    while low < high:
        middle = (low + high) // 2
        verdict = check(candidate.chain[middle], candidate.merged[: middle + 1])
        checks += 1
        if verdict.state == UNDECIDED:
            return None, verdict.line, checks
        if verdict.state == RED and new & set(verdict.parts):
            high, line = middle, verdict.line
        else:
            low = middle + 1
    return candidate.merged[high], line, checks

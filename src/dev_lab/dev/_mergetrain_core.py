"""THE MERGE TRAIN'S DECISION, pure: one candidate, ONE check, then fast-forward or bisect to the culprit.

The candidate is a CHAIN (:class:`Candidate`): rider *k* merged onto the commit holding riders ``0..k-1``, so every
prefix of the batch is already a commit. Bisecting therefore builds nothing: halving the suspects checks the chain
commit at the middle of them. The culprit is the FIRST rider whose merge turns the chain red -- two riders green on
their own bases whose union fails (dev-lab #1368) name the later one, with the line its red chain commit failed on.

Every effect is a door (:class:`Doors`): the git build, the check, the landing and the report. The verb
(:mod:`dev_lab.dev.forgemergetrain`) wires the real ones; the tests wire fakes.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

__all__ = ['GREEN', 'RED', 'UNDECIDED', 'Candidate', 'Check', 'Doors', 'Rider', 'TrainRun', 'Verdict', 'run_train']

GREEN: Final = 'green'
RED: Final = 'red'
UNDECIDED: Final = 'undecided'


@dataclass(frozen=True)
class Rider:
    """One admitted PR riding the train."""

    number: int
    branch: str
    head: str


@dataclass(frozen=True)
class Verdict:
    """What the check said of one commit: :data:`GREEN`, :data:`RED` with the failing *line*, or :data:`UNDECIDED`."""

    state: Literal['green', 'red', 'undecided']
    line: str = ''


@dataclass(frozen=True)
class Candidate:
    """The batch merged in order onto *base*: ``chain[k]`` holds ``merged[0..k]``; riders a real conflict kept out."""

    base: str
    merged: tuple[Rider, ...] = ()
    chain: tuple[str, ...] = ()
    #: Each rider left out and the paths it conflicts on with the chain before it.
    conflicted: tuple[tuple[Rider, tuple[str, ...]], ...] = ()

    @property
    def tip(self) -> str:
        """The candidate commit: the last of the chain, the base when nothing merged."""
        return self.chain[-1] if self.chain else self.base


#: Judges one commit holding *riders* on the base: the ONE check of the candidate (cargo, the claimed parts).
Check = Callable[[str, Sequence[Rider]], Verdict]


@dataclass(frozen=True)
class Doors:
    """The effects a train run composes."""

    #: Merge the riders in order onto the base: the :class:`Candidate`.
    build: Callable[[Sequence[Rider]], Candidate]
    check: Check
    #: Fast-forward the integration branch to the sha and mark each rider merged; one line said.
    land: Callable[[str, Sequence[Rider]], str]
    #: Post one line on a PR's thread.
    report: Callable[[int, str], None]
    #: Called once the run decided, whatever it decided (the verb deletes the train branches it published).
    finish: Callable[[], None] = lambda: None


@dataclass(frozen=True)
class TrainRun:
    """What one train run decided."""

    candidate: Candidate
    verdict: Verdict
    landed: tuple[Rider, ...] = ()
    #: The rider whose merge turned the chain red, and the line it failed on.
    culprit: tuple[Rider, str] | None = None
    #: Riders that re-enter the next train (the rest of a red batch, or every rider of an undecided one).
    requeued: tuple[Rider, ...] = ()
    #: How many chain commits were checked (1 for a green batch, 1 + ~log2 N for a bisected one).
    checks: int = 0
    lines: tuple[str, ...] = field(default=())


def run_train(riders: Sequence[Rider], doors: Doors, *, dry_run: bool = False) -> TrainRun:
    """Build the candidate of *riders*, check it ONCE; green lands it, red bisects to the culprit and reports it.

    *dry_run* builds and says, never checks, lands or reports.
    """
    try:
        return _run(riders, doors, dry_run=dry_run)
    finally:
        doors.finish()


def _run(riders: Sequence[Rider], doors: Doors, *, dry_run: bool) -> TrainRun:
    candidate = doors.build(riders)
    lines = [f'#{rider.number}: kept out -- conflicts on {", ".join(paths)}' for rider, paths in candidate.conflicted]
    for rider, paths in candidate.conflicted:
        if not dry_run:
            doors.report(rider.number, _conflict_line(rider, paths, candidate.base))
    if not candidate.merged or dry_run:
        lines.append(f'candidate {candidate.tip[:12]}: {_numbers(candidate.merged) or "no rider"} (not checked)')
        return TrainRun(candidate, Verdict(UNDECIDED), lines=tuple(lines))
    verdict = doors.check(candidate.tip, candidate.merged)
    if verdict.state == GREEN:
        lines.append(doors.land(candidate.tip, candidate.merged))
        return TrainRun(candidate, verdict, landed=candidate.merged, checks=1, lines=tuple(lines))
    if verdict.state == UNDECIDED:
        lines.append(f'candidate {candidate.tip[:12]} undecided ({verdict.line}): every rider re-enters the next train')
        return TrainRun(candidate, verdict, requeued=candidate.merged, checks=1, lines=tuple(lines))
    found, line, checks = _bisect(candidate, verdict.line, doors.check)
    if found is None:
        lines.append(f'bisect undecided ({line}): every rider re-enters the next train')
        return TrainRun(candidate, verdict, requeued=candidate.merged, checks=checks, lines=tuple(lines))
    doors.report(found.number, _culprit_line(found, line, candidate))
    rest = tuple(rider for rider in candidate.merged if rider != found)
    lines.append(f'candidate {candidate.tip[:12]} red: culprit #{found.number} -- {line}; re-enter: {_numbers(rest)}')
    return TrainRun(candidate, verdict, culprit=(found, line), requeued=rest, checks=checks, lines=tuple(lines))


def _bisect(candidate: Candidate, line: str, check: Check) -> tuple[Rider | None, str, int]:
    """The first rider whose chain commit is red, the line that commit failed on, and the checks spent.

    Invariant: the chain commit before ``low`` is green (the base, or a checked one) and ``chain[high]`` is red with
    *line*. ``None`` when a check in between is undecided.
    """
    low, high, checks = 0, len(candidate.merged) - 1, 1
    while low < high:
        middle = (low + high) // 2
        verdict = check(candidate.chain[middle], candidate.merged[: middle + 1])
        checks += 1
        if verdict.state == UNDECIDED:
            return None, verdict.line, checks
        if verdict.state == RED:
            high, line = middle, verdict.line
        else:
            low = middle + 1
    return candidate.merged[high], line, checks


def _numbers(riders: Sequence[Rider]) -> str:
    return ' '.join(f'#{rider.number}' for rider in riders)


def _culprit_line(rider: Rider, line: str, candidate: Candidate) -> str:
    before = candidate.merged[: candidate.merged.index(rider)]
    onto = f' merged after {_numbers(before)}' if before else ''
    return (
        f'MERGE TRAIN: #{rider.number} (head {rider.head[:12]}){onto} on {candidate.base[:12]} turns the candidate '
        f'red -- {line}. The rest of the batch re-enters the next train; door: push a fix on this head, the next '
        f'train takes it.'
    )


def _conflict_line(rider: Rider, paths: Sequence[str], base: str) -> str:
    return (
        f'MERGE TRAIN: #{rider.number} (head {rider.head[:12]}) conflicts with the batch on {base[:12]} on '
        f'{", ".join(paths)}; door: python -m dev_lab.dev.forge sync on this head, the next train takes it.'
    )

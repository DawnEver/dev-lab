"""THE TRAIN'S STACKING GUARD: a member built on another open PR's unlanded commits is refused BY NAME.

v1 forum #1 67469, made precise by 67561 (integrator, 2026-12-01, three stacking incidents in one day): a train
candidate MAY share commits with another open PR only when that PR is IN THE SAME TRAIN, EARLIER in its order, AND
the dependency is DECLARED in the dependent's description as ``builds on #N`` (:data:`BUILDS_ON`). Everything else is
refused: a shared unlanded commit with a PR not in the train, or later in it, or not declared.

"Builds on" is git's own answer: the merge base of the candidate's head and the other PR's head is NOT an ancestor
of the integration and is not the candidate's own head -- the candidate carries a commit of the other PR that has not
landed (a candidate that is itself the prefix of the other is what the other builds on, not the reverse).
:func:`stacked` reads it over every open PR; :func:`guard` raises the refusal naming the candidate, the PR it is
stacked on and the doors.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dev_lab.dev.checkout import git_out

__all__ = ['BUILDS_ON', 'OpenPull', 'Stack', 'declared', 'guard', 'stacked']

#: The declaration a dependent PR's description carries, one per PR it builds on (67561).
BUILDS_ON: Final = re.compile(r'\bbuilds on #(\d+)', re.IGNORECASE)


@dataclass(frozen=True)
class OpenPull:
    """An open pull request as the guard reads it: its number, its head commit and its description."""

    number: int
    head: str
    body: str


@dataclass(frozen=True)
class Stack:
    """Member *member* shares unlanded commits with open PR *on*; *why* is the refusal, empty when admitted."""

    member: int
    on: int
    why: str


def declared(body: str) -> frozenset[int]:
    """The PR numbers a description declares it ``builds on``."""
    return frozenset(int(one) for one in BUILDS_ON.findall(body))


def _builds_on(tree: Path, base: str, head: str, other: str) -> bool:
    """Whether *head* carries a commit of *other* not on *base* -- not when *head* is itself a prefix of *other*."""
    joint = (git_out(tree, 'merge-base', head, other) or '').strip()
    if not joint or joint == (git_out(tree, 'rev-parse', head) or '').strip():
        return False
    return git_out(tree, 'merge-base', '--is-ancestor', joint, base) is None


def stacked(tree: Path, base: str, order: Sequence[tuple[int, str]], pulls: Sequence[OpenPull]) -> list[Stack]:
    """Each (member, open PR) pair sharing a commit not on *base*, judged against the train *order*."""
    place = {number: at for at, (number, _) in enumerate(order)}
    bodies = {pull.number: pull.body for pull in pulls}
    found: list[Stack] = []
    for number, head in order:
        for pull in pulls:
            if pull.number == number or not pull.head or not _builds_on(tree, base, head, pull.head):
                continue
            if pull.number not in place:
                why = f'#{pull.number} is not in this train'
            elif place[pull.number] > place[number]:
                why = f'#{pull.number} is ordered after it'
            elif pull.number not in declared(bodies.get(number, '')):
                why = f'#{number} does not declare "builds on #{pull.number}"'
            else:
                why = ''
            found.append(Stack(number, pull.number, why))
    return found


def guard(tree: Path, base: str, order: Sequence[tuple[int, str]], pulls: Sequence[OpenPull]) -> str:
    """The refusal of every inadmissible stack, one line each with its doors; ``''`` when none."""
    lines = [
        f'#{one.member} is stacked on #{one.on} ({one.why}). Door: land #{one.on} first, or re-cut #{one.member} from '
        f'{base}; or put #{one.on} earlier in this train and declare "builds on #{one.on}" in #{one.member}'
        for one in stacked(tree, base, order, pulls)
        if one.why
    ]
    return '\n'.join(lines)

"""AN INTEGRATION TIP IS VERIFIED INCREMENTALLY: it stands on its nearest PASS ancestor plus what changed since.

User ruling D141 (2026-12-06): no landing pause waits for a verdict -- integration keeps landing, and once a
tip stands PASS a later tip is judged by testing only what changed since that PASS, never a full re-run.

THE PRODUCER'S SIDE (:func:`increment`). For an integration head the BASE is the nearest first parent (at most
:data:`DEPTH` back) that :func:`stands` PASS; the run covers the test files whose footprint
(:mod:`dev_lab.dev.footprint`) meets ``git diff base tip`` (a changed lock resolved to its importers,
:func:`dev_lab.dev.lockreach.resolve_lock`). A path in every footprint -- pytest's configuration, the
interpreter pin, ``pyproject.toml`` (where every part is declared), a root ``conftest.py``, a declared
``everywhere`` glob -- reaches every test, so the selection widens to FULL by itself; so does any doubt, and so
does a tip with no PASS ancestor. The part is posted at scope ``incremental`` naming ``base=<sha12>``
(:class:`dev_lab.dev.partfacts.Part`); ``ran`` counts what the delta reached.

THE PROMOTER'S SIDE (:func:`stands`). A commit stands PASS when every required part stands PASS at scope
``full``, or at scope ``incremental`` on a base that is its ancestor and itself stands PASS -- transitively,
each link verified, at most :data:`DEPTH` links; a missing link is named. ``forge request full`` stays the
explicit door to a full run.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.hpc.declared import pyproject_at
from lab_commons.hpc.shell import FULL, INCREMENTAL
from lab_commons.outcomes import Conclusion

from dev_lab.dev._forgebackends import FORGE_SERVE
from dev_lab.dev.footprint import Footprints
from dev_lab.dev.forgecarry import changed_paths
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import CommitStatus, status_history
from dev_lab.dev.hostedparts import hosted_parts
from dev_lab.dev.jobparts import off_gate
from dev_lab.dev.lockreach import resolve_lock
from dev_lab.dev.partdoor import door, tests_kind
from dev_lab.dev.partfacts import Part
from dev_lab.dev.platformparts import UndeclaredPart, derived, required_at, standing
from dev_lab.dev.roles import optional_needs_from, optional_parts
from dev_lab.dev.trialmerge import contains, hold_head, rev
from dev_lab.dev.unproduced import unproduced_waived
from dev_lab.dev.verdictenv import verdict_policy_at

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['DEPTH', 'Increment', 'Verdict', 'affected', 'base_of', 'increment', 'stands']

#: How many first parents a base is searched among, and how many incremental links a chain may have.
DEPTH: Final = 64


@dataclass(frozen=True)
class Verdict:
    """Whether a commit's parts stand PASS (full, or incremental on a verified base), and why not."""

    result: Conclusion
    problems: tuple[str, ...] = ()
    #: The derived parts no producer of the client's forge wires: waived, never waited on (named by promote).
    off: frozenset[str] = field(default_factory=frozenset[str])


@dataclass(frozen=True)
class Increment:
    """What an incremental integration run covers: the test files *tests* reached by ``git diff base tip``."""

    base: str
    tests: frozenset[str]


def _off_gate(root: Path, client: Client, sha: str, statuses: Sequence[CommitStatus]) -> frozenset[str]:
    """The derived parts no producer *client*'s forge wires, waived (a heavy test: kept, never waited on).

    On GitHub (Actions alone, user ruling 2026-11-11) that is each part no Actions job produces
    (:func:`dev_lab.dev.jobparts.off_gate`).
    """
    if FORGE_SERVE in client.backend.producers:
        return frozenset()
    try:
        declared = hosted_parts(pyproject_at(root, sha))
    except ValueError, subprocess.SubprocessError:
        declared = {}
    return off_gate(derived(statuses), declared)


def stands(
    root: Path, client: Client, sha: str, *, depth: int = DEPTH, seen: dict[str, Verdict] | None = None
) -> Verdict:
    """The :class:`Verdict` of commit *sha*: each required part full, or incremental on a standing base.

    The base must be an ancestor of *sha* and itself stand, at most *depth* links (module docstring); *seen* holds
    the answers of one walk. The walk's first commit is fetched when this checkout lacks it (:func:`hold_head`,
    raising :class:`~dev_lab.dev.trialmerge.HeadAbsent`): its declaration is read from the local object store.
    """
    seen = {} if seen is None else seen
    if sha in seen:
        return seen[sha]
    if depth == DEPTH:
        hold_head(root, sha)
    statuses = status_history(client, sha)  # every fact: another env or policy never overwrote one
    off = _off_gate(root, client, sha, statuses)
    try:
        required = required_at(root, sha)
    except UndeclaredPart as why:
        return Verdict(Conclusion.INCONCLUSIVE, (str(why),), off)
    optional = optional_parts(derived(statuses), optional_needs_from(pyproject_at(root, sha)))
    waived = (unproduced_waived(root, sha, statuses) | off | optional) - required
    policy = verdict_policy_at(root, sha)
    named = door(root, sha, tests_kind(root))
    parts = standing(statuses, head=sha, waived=waived, required=required, policy=policy, door=named)
    if parts.result is not Conclusion.PASS:
        seen[sha] = Verdict(parts.result, parts.problems, off)
        return seen[sha]
    problems = [
        problem
        for part in parts.parts
        if (problem := _unasked(sha, part) or _link(root, client, sha, part, depth=depth, seen=seen))
    ]
    seen[sha] = Verdict(Conclusion.INCONCLUSIVE if problems else Conclusion.PASS, tuple(problems), off)
    return seen[sha]


def _unasked(sha: str, part: Part) -> str:
    """Why *part* leaves tests of *sha* unanswered (:func:`dev_lab.dev.forgescope.awaiting_of`), ``''`` if none."""
    if not part.awaiting:
        return ''
    return (
        f'{part.platform} left {part.awaiting} long test(s) without an answer, named in its record; '
        f'`forge request full --sha {sha}` runs them'
    )


def _link(root: Path, client: Client, sha: str, part: Part, *, depth: int, seen: dict[str, Verdict]) -> str:
    """Why *part* of *sha* does not stand as a link of the chain, ``''`` when it does."""
    name, scope, cited = part.platform, part.scope, part.base
    if scope == FULL:
        return ''
    head = f'{name} is PASS of scope {scope}'
    if scope != INCREMENTAL or not cited:
        return f'{head} citing no base; only full, or incremental on a base standing PASS, counts here (D141)'
    base = rev(root, cited)
    if base is None or base == sha or not contains(root, sha, base):
        return f'{head} on base {cited}, which is no ancestor of {sha[:12]}: the chain has no link there'
    if depth <= 0:
        return f'{head} on base {cited}: the chain exceeds {DEPTH} incremental links; `forge request full` runs it'
    below = stands(root, client, base, depth=depth - 1, seen=seen)
    if below.result is Conclusion.PASS:
        return ''
    return f'{head} on base {cited}, which does not stand PASS: ' + ('; '.join(below.problems) or below.result.name)


def base_of(root: Path, client: Client, tip: str, *, judge: Callable[[str], Verdict] | None = None) -> str | None:
    """The nearest first parent of *tip* (at most :data:`DEPTH` back) that :func:`stands` PASS; ``None``: none."""
    seen: dict[str, Verdict] = {}
    judge = judge or (lambda sha: stands(root, client, sha, seen=seen))
    listed = _door.run(
        ['git', '-C', str(root), 'rev-list', '--first-parent', f'--max-count={DEPTH}', f'{tip}^'],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=300,
    )  # fmt: skip
    for sha in listed.stdout.split() if listed.returncode == 0 else ():
        if judge(sha).result is Conclusion.PASS:
            return sha
    return None


def affected(root: Path, base: str, tip: str) -> frozenset[str] | None:
    """The test files at *tip* whose footprint meets ``git diff base tip``; ``None`` runs FULL.

    ``None`` when the reach is every test file, nothing, or in doubt (no ancestry, an unreadable declaration).
    """
    changed = changed_paths(root, base, tip)
    if not changed:
        return None
    try:
        changed, prints = resolve_lock(root, base, tip, changed), Footprints.at(root, tip)
    except ValueError, subprocess.SubprocessError:
        return None
    tests = prints.tests()
    reached = frozenset(test for test in tests if prints.reaches(test, changed))
    return reached if reached and len(reached) < len(tests) else None


def increment(root: Path, client: Client, tip: str) -> Increment | None:
    """The :class:`Increment` integration head *tip* runs; ``None`` runs it FULL (module docstring)."""
    try:
        base = base_of(root, client, tip)
    except ForgeCallFailed, ValueError, OSError, subprocess.SubprocessError:  # doubt runs everything
        return None
    tests = affected(root, base, tip) if base else None
    return Increment(base, tests) if base and tests is not None else None


__provenance__ = ('original',)

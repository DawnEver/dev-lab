"""``forge land``'s CHECKS of one tree: the family's static judges, run in a detached worktree, each bounded.

ONE check set for both moments of a landing (:mod:`dev_lab.dev.forgeland`): BEFORE the merge, on the tree the merge
would make, so a red PR is skipped instead of landing red; and AFTER it, on integration's new tip, so an untested
landing never leaves integration refusing every verify (consumer #2102, #2138). The set is what ``verify`` runs beside
pytest -- OWNER-DAG (:mod:`dev_lab.dev.ownerdag`) and each :data:`~dev_lab.dev.verifysteps.LINT_STEPS` step -- plus
``cargo check`` of every workspace (:func:`dev_lab.dev.cargoargv.argv`) when the change touches Rust (consumer #2227:
a removed fn still called). The tests stay the forge's (VERDICTS-FROM-THE-FORGE). Nothing runs in the caller's
checkout: the tree is :func:`dev_lab.dev.throwawaytree.detached_worktree`'s, removed after. Every check is bounded
by what is left of the PR's deadline; past it :class:`DeadlineSpent` names the check.

JUDGED BY WHAT IT ADDS (user ruling D13). A red check is kept as its FINDINGS, each a fingerprint (:func:`findings`):
for a line-oriented linter ``file: message`` WITHOUT the line and column, so an unrelated shift is no new red; for an
output with no per-finding structure the whole output. Before the merge, :func:`reds_added` compares a red tree with
the base it merges into, checked within the same deadline: a finding the base carries is said as CARRIED, one line,
and holds nothing; a finding new to the tree -- in a check the base passes, or new inside one it already fails
(:func:`dev_lab.dev.failprint.new_subjects`) -- is the red. After the merge, :func:`landing_reds` judges integration's
new tip by the same rule against the tip it merged onto (the base the pre-merge check compared against): only a
finding the landing ADDED means it broke integration; a carried one is said, one line, and the pass goes on.

THE SERVER'S TYPE CHECK IS TAKEN, NOT REPEATED (toolchain D316). The ``verify`` a forge Actions run makes checks the
types of the tree beside its tests, and a type red is a red of its base part (``::verify::pyright``). So when a commit
of the VERY tree checked here -- the commit itself, or a parent of it -- stands PASS at scope full in a base part that
forge Actions ran there, :func:`typed_at` names it and the step :data:`TYPES` is left out, said in one line. A carried
part, a part of less than the full scope, one a serve host produced (it runs the tests alone) and a tree that differs
by one byte all leave the step in. Every other check runs as before.

THE BASE IS MEASURED WITH THE MERGE TREE'S INSTRUMENT: only the code differs. The configuration a check reads from its
tree -- the scratch sink the ruff steps exclude -- is the merge tree's (:attr:`Checked.scratch`), applied to the
base's root, so a PR that migrates that configuration is judged against a base the old reader cannot read. A base whose
check setup still refuses (a :class:`~dev_lab.dev.typedrefusal.TypedRefusal`) is said, one line, and the merge tree is
judged whole.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.hpc.shell import FULL
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev import cargoargv, cargostep
from dev_lab.dev.codeplace import scratch_placement
from dev_lab.dev.failprint import new_subjects, subjects_of
from dev_lab.dev.harness import child_env
from dev_lab.dev.partdoor import by_ci, tests_kind
from dev_lab.dev.platformparts import BASE, part_context, parts_of
from dev_lab.dev.throwawaytree import detached_worktree
from dev_lab.dev.trialmerge import same_tree
from dev_lab.dev.typedrefusal import TypedRefusal
from dev_lab.dev.verifysteps import LINT_STEPS, lint_arguments

if TYPE_CHECKING:
    from dev_lab.dev.forgestatus import CommitStatus

__all__ = [
    'OWNER_DAG',
    'TYPES',
    'Checked',
    'DeadlineSpent',
    'commands',
    'findings',
    'landing_reds',
    'reds_added',
    'run_checks',
    'rust_touched',
    'typed_at',
]

#: The OWNER-DAG check's name, as an outcome names it.
OWNER_DAG: Final = 'ownerdag'
#: The type check among :data:`~dev_lab.dev.verifysteps.LINT_STEPS`: the one step that needs gigabytes of the box.
TYPES: Final = 'pyright'
_TAIL: Final = 160
#: How many findings of one check a said red names before ``+N more``.
_SHOWN: Final = 3
#: A line-oriented finding: ``file:line[:col]`` and its message (a bare ``-->`` location: ruff's and rustc's).
_AT: Final = re.compile(r'^\s*(?:-->\s*)?(?P<file>(?:[A-Za-z]:)?[^\s:]+):\d+(?::\d+)?(?P<message>(?:[\s:].*)?)$')


class DeadlineSpent(Exception):
    """The PR's deadline ran out; the message names the phase it ran out in."""


@dataclass(frozen=True)
class Checked:
    """The checks of one tree: each failed check's findings (:func:`findings`) by its name; green when none failed."""

    findings: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    #: The scratch sink, relative to the root, its ruff steps excluded: the configuration a base run is measured with.
    scratch: str | None = None

    @property
    def green(self) -> bool:
        """Whether every check passed."""
        return not self.findings

    @property
    def failed(self) -> tuple[str, ...]:
        """Each failed check as ``name (its first findings)``."""
        return tuple(_said(name, found) for name, found in self.findings.items())


def _said(name: str, found: frozenset[str]) -> str:
    shown = [_last_line(one) for one in sorted(found)[:_SHOWN]]
    more = f'; +{len(found) - _SHOWN} more' if len(found) > _SHOWN else ''
    return f'{name} ({"; ".join(shown)}{more})' if shown else name


def findings(text: str) -> frozenset[str]:
    """The fingerprints of a failed check's output *text*, one per finding (module docstring).

    Its ``failure-subject:`` lines when it says any (:func:`dev_lab.dev.failprint.subjects_of`); else each
    ``file:line[:col] message`` line as ``file: message`` (a bare location line takes the line above as its message);
    else the whole output.
    """
    if said := subjects_of(text):
        return said
    found: set[str] = set()
    above = ''
    for line in text.splitlines():
        if at := _AT.match(line):
            path = at['file'].replace('\\', '/').lstrip('/')
            found.add(f'{path}: {at["message"].strip(" :-") or above}')
        elif line.strip():
            above = line.strip()
    return frozenset(found) or frozenset({text.strip()})


def rust_touched(paths: Iterable[str]) -> bool:
    """Whether *paths* change Rust: a ``.rs`` file or a ``Cargo.toml``."""
    return any(path.endswith('.rs') or PurePosixPath(path).name == 'Cargo.toml' for path in paths)


def typed_at(root: Path, sha: str, statuses: Callable[[str], Sequence[CommitStatus]]) -> str:
    """The commit of *sha*'s very tree whose types forge Actions checked (module docstring); ``''`` when none."""
    for one in same_tree(root, sha):
        if not by_ci(root, one, tests_kind(root))(part_context(BASE)):
            continue
        part = parts_of(statuses(one))[0].get(BASE)
        if part and part.result is Conclusion.PASS and part.scope == FULL and not part.carried:
            return one
    return ''


def commands(tree: Path, *, rust: bool, scratch: str | None = None) -> list[tuple[str, list[str]]]:
    """``(name, argv)`` of every check of *tree*, in order; ``cargo check`` per workspace only when *rust*.

    *scratch*: the sink the ruff steps exclude, relative to *tree* (:func:`~dev_lab.dev.verifysteps.lint_arguments`);
    ``None`` reads *tree*'s placement.
    """
    found = [(OWNER_DAG, [sys.executable, '-m', 'dev_lab.dev.ownerdag'])]
    found += [
        (name, [sys.executable, '-m', *lint_arguments(tree, arguments, scratch=scratch)])
        for name, arguments in LINT_STEPS
    ]
    if rust:
        cargo = shutil.which('cargo') or 'cargo'
        found += [
            (f'cargo check {one}', cargoargv.argv(cargo, one, 'check')) for one in cargostep.tracked_workspaces(tree)
        ]
    return found


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:_TAIL] if lines else ''


def _output(done: subprocess.CompletedProcess[str], tree: Path) -> str:
    """*done*'s output, the check tree's path dropped (the base's tree is another); ``exit N`` when it says nothing."""
    text = f'{done.stdout}\n{done.stderr}'
    for spelled in {str(tree), tree.as_posix(), str(tree.resolve()), tree.resolve().as_posix()}:
        text = text.replace(spelled, '')
    return text if text.strip() else f'exit {done.returncode}'


def run_checks(
    root: Path, sha: str, *, rust: bool, until: float, now: Callable[[], float], scratch: str | None = None,
    typed: str = '',
) -> Checked:  # fmt: skip
    """Every :func:`commands` check of commit *sha* of *root*, each within what is left before *until* (on *now*).

    *scratch* given (another run's :attr:`Checked.scratch`) is the configuration used instead of *sha*'s placement;
    the one used is recorded. *typed* (:func:`typed_at`) names where its types were checked: not again.
    RAISES :class:`DeadlineSpent` naming the check the deadline ran out in.
    """
    failed: dict[str, frozenset[str]] = {}
    if typed:
        emit(f'[land] {TYPES} of {sha[:12]}: taken from the full base part of {typed[:12]}, the same tree', flush=True)
    with detached_worktree(root, sha) as tree:
        scratch = scratch_placement(tree).scratch if scratch is None else scratch
        for name, argv in commands(tree, rust=rust, scratch=scratch):
            if typed and name == TYPES:
                continue
            if (left := until - now()) <= 0:
                msg = f'before the check `{name}` of {sha[:12]}'
                raise DeadlineSpent(msg)
            try:
                done = _door.run(argv, cwd=tree, input='', capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=left, check=False,
                                 env=child_env({'PYO3_PYTHON': sys.executable}))  # fmt: skip
            except subprocess.TimeoutExpired:
                msg = f'in the check `{name}` of {sha[:12]} (cut after {left:.0f} s)'
                raise DeadlineSpent(msg) from None
            if done.returncode:
                failed[name] = findings(_output(done, tree))
    return Checked(failed, scratch)


def reds_added(check: Callable[[str, str | None], Checked], sha: str, base: str, *, moment: str) -> Checked:
    """*check* of commit *sha*, judged by the findings it ADDS to *base*'s (module docstring); *base* empty: whole.

    *check* takes a commit and the configuration to measure it with (``None``: its own). *base* is checked only when
    *sha* is red, by the same *check* (so within the same deadline) with *sha*'s configuration; the findings it
    carries are said, one line, naming the *moment* (``pre-merge``, ``post-merge``). A base whose check setup refuses
    is said, one line, and *sha* is judged whole.
    """
    checked = check(sha, None)
    if checked.green or not base:
        return checked
    try:
        known = check(base, checked.scratch).findings
    except TypedRefusal as refused:
        first = next(iter(str(refused).splitlines()), '')
        emit(f'[land] {moment} check of {sha[:12]}: base {base[:12]} cannot be checked: {refused.wall}: {first}; '
             'judging the merge tree whole', flush=True)  # fmt: skip
        return checked
    inside = new_subjects({'': checked.findings}, {'': known})
    new = {name: inside.get(('', name), frozenset()) if name in known else found
           for name, found in checked.findings.items()}  # fmt: skip
    carried = Checked(
        {name: kept for name, found in checked.findings.items() if (kept := found & known.get(name, frozenset()))}
    )
    if carried.findings:
        emit(f'[land] {moment} check of {sha[:12]}: carried red, already on {base[:12]} and not added: '
             f'{"; ".join(carried.failed)}', flush=True)  # fmt: skip
    return Checked({name: found for name, found in new.items() if found})


def landing_reds(check: Callable[[str, str | None], Checked], tip: str, before: str) -> Checked:
    """The post-merge check of integration's new *tip*: the findings it ADDS to *before*, the tip it merged onto.

    One rule for both moments (:func:`reds_added`); a spent deadline is the red, naming where it ran out.
    """
    try:
        return reds_added(check, tip, before, moment='post-merge')
    except DeadlineSpent as spent:
        return Checked({f'the post-merge check ran out of time {spent}': frozenset()})


# ORIGINAL: 2026-12-04, the integrator's landing script's pre- and post-merge checks as one bounded set
__provenance__ = ('original',)

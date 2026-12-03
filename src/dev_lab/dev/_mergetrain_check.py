"""THE UNION CHECK as a LANDING WALL: the merge decision asks it; the forge's own auto-merge stays the only pusher.

:func:`union_walls` is asked by :func:`dev_lab.dev.forgelanding.landing_walls` (never at break-glass, which waives
the tests). It builds the union (:func:`build_candidate`): every admissible head -- an open, non-draft, unheld PR
into the declared integration branch, the judged one among them -- merged BY NUMBER onto ``origin/<integration>``;
checks its tip ONCE (:func:`cargo_check`) and, on a new red, bisects to the culprit
(:func:`dev_lab.dev._mergetrain_core.judge_union`). The order is one for every judgment, so two heads whose union
fails never refuse each other: the later is the culprit, the earlier lands, and the later is judged again on the new
base. It refuses the judged PR only when IT is the culprit and the red is NEW: a part no rider puts on record
(``Red-On-Record:``, :func:`dev_lab.dev.forgemergewaits.recorded_parts`) and the base does not already stand red on
(RED-INTEGRATION-MERGES: integration may be red, only the trunk is green). A culprit that is another rider is that
rider's wall, said when the forge judges it. An undecided check refuses nobody.

* :func:`build_candidate` -- from git objects alone, no checkout or index: each step is the catch-up's three-way
  merge (:func:`dev_lab.dev.prcatchup.merged_tree`, a ONE-SOURCE ``*.lock`` conflict taking the chain's side whole)
  committed with ``commit-tree``; a real conflict keeps that rider out, a head the chain holds adds no commit.
* :func:`cargo_check` -- ``cargo check --locked`` and ``cargo clippy --locked -- -D warnings`` on every crate the
  commit touches from the base, each through the boxed cargo door (:mod:`dev_lab.dev.cargobox`) in a disposable
  detached tree (:func:`dev_lab.dev.scratchtree.scratch`): dev-lab #1368's class -- two PRs green alone whose union
  does not compile -- in minutes, on the serve host. Its red is part ``tests/cargo``. The heads' own ``tests/<part>``
  verdicts stay the merge decision's reading (:func:`dev_lab.dev.forgemergewaits.status_waits`).
* :func:`checks` -- the first non-green of several, in order.

A union already judged (same base, same heads in the same order) is answered from memory, never re-checked.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev import cargostep
from dev_lab.dev._mergetrain_core import GREEN, RED, UNDECIDED, Candidate, Check, Rider, Union, Verdict, judge_union
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgehold import is_held
from dev_lab.dev.forgemergewaits import recorded_parts
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.labsession import trailers
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.prcatchup import ONE_SOURCE, CatchUpError, merged_tree
from dev_lab.dev.scratchtree import discard, scratch

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'CARGO_PART',
    'CARGO_STEPS',
    'UNION',
    'build_candidate',
    'cargo_check',
    'checks',
    'failing_line',
    'touched_crates',
    'union_walls',
]

UNION: Final = 'LANDING-UNION-STAYS-GREEN'
#: The part a cargo red names, so a ``Red-On-Record: tests/cargo -- ...`` line puts it on record.
CARGO_PART: Final = f'{CONTEXT_PREFIX}{cargostep.PART}'
#: The cargo commands each touched crate must pass, each run as ``cargo <step> --manifest-path <crate>``.
CARGO_STEPS: Final = (('check', '--locked'), ('clippy', '--locked', '--', '-D', 'warnings'))
_CARGO_WALL_S: Final = 3600
_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120
_MEMORY_CAP: Final = 64

#: Runs one argv in a tree: ``(exit code, combined output)``.
Runner = Callable[[Sequence[str], Path], tuple[int, str]]
#: Merges riders in order onto a base commit: the :class:`Candidate`.
Build = Callable[[Path, str, Sequence[Rider]], Candidate]

_judged: dict[tuple[str, tuple[str, ...]], Union] = {}


def _git(root: Path, *args: str, stdin: str | None = None) -> str:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='surrogateescape',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode:
        msg = f'git {args[0]} failed: {done.stderr.strip()}'
        raise CatchUpError(msg)
    return done.stdout


def _holds(root: Path, tip: str, head: str) -> bool:
    argv = [_GIT, '-C', str(root), 'merge-base', '--is-ancestor', head, tip]
    return not _door.run(argv, check=False, timeout=_GIT_TIMEOUT_S).returncode


def build_candidate(
    root: Path, base: str, riders: Sequence[Rider], *, one_source: Sequence[str] = ONE_SOURCE
) -> Candidate:
    """Merge *riders* in order onto commit *base* in *root*'s object store: the :class:`Candidate` chain."""
    tip, merged, chain, conflicted = base, list[Rider](), list[str](), list[tuple[Rider, tuple[str, ...]]]()
    for rider in riders:
        if _holds(root, tip, rider.head):
            continue
        tree, real, taken = merged_tree(root, tip, rider.head, side=tip, one_source=one_source)
        if real:
            conflicted.append((rider, real))
            continue
        declared = [f"{path}: one-source -- regenerated from one source, the union's side whole" for path in taken]
        subject = f'chore(merge): union check #{rider.number} {rider.branch}'
        message = '\n\n'.join(part for part in (subject, '\n'.join(declared), '\n'.join(trailers())) if part) + '\n'
        tip = _git(root, 'commit-tree', tree, '-p', tip, '-p', rider.head, '-F', '-', stdin=message).strip()
        merged.append(rider)
        chain.append(tip)
    return Candidate(base, tuple(merged), tuple(chain), tuple(conflicted))


def touched_crates(root: Path, base: str, sha: str) -> tuple[str, ...]:
    """The ``Cargo.toml`` manifests owning a path *sha* changes from *base*: the nearest one above it."""
    manifests = {
        str(PurePosixPath(path).parent)
        for path in _git(root, 'ls-tree', '-r', '--name-only', sha).splitlines()
        if PurePosixPath(path).name == 'Cargo.toml'
    }
    owners: set[str] = set()
    for path in _git(root, 'diff', '--name-only', base, sha).splitlines():
        for folder in PurePosixPath(path).parents:
            if str(folder) in manifests:
                owners.add((folder / 'Cargo.toml').as_posix())
                break
    return tuple(sorted(owners))


def _run(argv: Sequence[str], cwd: Path) -> tuple[int, str]:
    done = _door.run(
        list(argv),
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=_CARGO_WALL_S,
    )
    return done.returncode, done.stdout + done.stderr


def failing_line(output: str) -> str:
    """The first ``error`` line of a cargo run's output, else its last non-empty line."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return next((line for line in lines if line.startswith('error')), lines[-1] if lines else 'no output')


def cargo_check(root: Path, base: str, *, run: Runner = _run) -> Check:
    """The boxed cargo check of a commit against *base*; green when it touches no crate (the base itself included)."""

    def judged(sha: str, _riders: Sequence[Rider]) -> Verdict:
        crates = touched_crates(root, base, sha) if sha != base else ()
        if not crates:
            return Verdict(GREEN)
        name = f'union-{sha[:12]}'
        made = scratch(root, name, sha)
        if not made.startswith('made'):
            return Verdict(UNDECIDED, f'no tree for {sha[:12]}: {made}')
        tree = Path(made.split()[1])
        try:
            for crate in crates:
                for step in CARGO_STEPS:
                    argv = [sys.executable, '-m', 'dev_lab.dev.cargobox', '--', 'cargo', step[0]]
                    code, output = run([*argv, '--manifest-path', crate, *step[1:]], tree)
                    if code:
                        return Verdict(RED, f'cargo {step[0]} {crate}: {failing_line(output)}', (CARGO_PART,))
        finally:
            discard(root, name)
        return Verdict(GREEN)

    return judged


def checks(*ordered: Check) -> Check:
    """Each of *ordered* in turn; the first verdict that is not green, else green."""

    def judged(sha: str, riders: Sequence[Rider]) -> Verdict:
        for one in ordered:
            verdict = one(sha, riders)
            if verdict.state != GREEN:
                return verdict
        return Verdict(GREEN)

    return judged


def _admissible(client: Client, pull: PullRequest, integration: str) -> list[PullRequest]:
    """The open, non-draft, unheld PRs into *integration* with a head, *pull* among them, by number."""
    others = [
        one
        for one in pr_list(client)
        if one.number != pull.number
        and one.base == integration
        and one.head_sha
        and not one.draft
        and not is_held(one.labels)
    ]
    return sorted([*others, pull], key=lambda one: one.number)


def union_walls(
    root: Path,
    client: Client,
    pull: PullRequest,
    *,
    build: Build = build_candidate,
    check: Callable[[Path, str], Check] = cargo_check,
) -> list[Wall]:
    """:data:`UNION` when *pull* is the culprit of a NEW red on the union of admissible heads; else empty."""
    integration = load_policy(root).integration
    members = _admissible(client, pull, integration)
    riders = [Rider(one.number, one.head, one.head_sha) for one in members]
    try:
        base = _git(root, 'rev-parse', '--verify', f'refs/remotes/origin/{integration}^{{commit}}').strip()
        key = (base, tuple(rider.head for rider in riders))
        if (union := _judged.get(key)) is None:
            recorded = frozenset[str]().union(*(recorded_parts(one.body) for one in members))
            union = judge_union(build(root, base, riders), check(root, base), recorded=recorded)
            if len(_judged) >= _MEMORY_CAP:
                _judged.clear()
            _judged[key] = union
    except CatchUpError:
        return []  # a union that cannot be built is undecided, and an undecided check refuses nobody
    if union.culprit is None or union.culprit[0].number != pull.number:
        return []
    rider, line = union.culprit
    before = union.candidate.merged[: union.candidate.merged.index(rider)]
    onto = f' merged after {" ".join(f"#{one.number}" for one in before)}' if before else ''
    return [
        Wall(
            UNION,
            f'#{pull.number} head {rider.head[:12]}{onto} on {integration} {union.candidate.base[:12]} brings a NEW '
            f'red to the union of admissible heads ({", ".join(union.new)}) -- {line}',
            'push a fix on this head (the forge re-checks the union on its next tick); a red you accept goes on '
            'record as a `Red-On-Record: <part> -- <residual>` line in the PR body',
        )
    ]

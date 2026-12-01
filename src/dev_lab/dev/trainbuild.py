"""THE TRAIN'S BUILD: N member PRs composed into ONE branch -- ``forge train build`` and ``show``.

The verbs are :mod:`dev_lab.dev.forgetrain`.

It COMPOSES what exists and adds only the ordering and the record; the record is git itself, never a file:

* :func:`train_build` -- the worktree ``train-<name>`` (task-named, on a new ``pr/<task>/train-<name>``) cut from
  origin's DECLARED integration branch (:mod:`dev_lab.dev.lanepolicy`), its venv a REUSED lock-identical one where a
  donor exists (:func:`dev_lab.dev.trainnative.train_venv`), each member head merged ``--no-ff`` in order. A conflicted
  file is merged only from its ``--resolve`` declaration (asked of :func:`dev_lab.dev.trialmerge.trial` before any
  merge), written in the MERGE-RESOLUTION-DECLARED grammar (:mod:`dev_lab.dev.mergeresolution`); the build then stops
  for the integrator to resolve the declared files, and the same build re-run commits and resumes. An undeclared
  conflict refuses, naming the door, the classes, and the LARGEST clean set with every conflicting pair and its files
  (:mod:`dev_lab.dev.trainprobe`).
* THE GUARD is DERIVED from ``freeze.toml`` (:mod:`dev_lab.dev.frozen`), at the base and at the train head, never a
  list: a member touching a frozen path is refused without ``--frozen``, and a frozen batch or a change to
  ``freeze.toml`` must pass :func:`dev_lab.dev.frozen.check` (the user's consent receipt).
* THE NATIVE REBUILD keyed on build identity, then ``cargo test`` and ``clippy`` on the train head with their counts
  recorded as a git note (:mod:`dev_lab.dev.trainnative`).
* THE D327 GATE of a frozen batch: verify on the declared ``frozen_tests`` plus each touched record's producers and
  consumers, DECLARED once in ``[tool.dev_lab.train] records`` (a TOML of ``[record.<name>] producers = [...],
  consumers = [...]`` whose directory is the schema); a touched record declaring no producers refuses.
* :func:`train_show` -- the members READ BACK from their merge subjects (:data:`TRAIN_SUBJECT`), the cargo counts
  from the head's note.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import frozen
from dev_lab.dev.checkout import worktrees
from dev_lab.dev.family import declared_table
from dev_lab.dev.harness import child_env
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.mergeresolution import CLASSES, conflicted
from dev_lab.dev.scratchtree import lane
from dev_lab.dev.trainnative import (
    CargoCounts,
    NativeSeam,
    cargo_counts,
    native_seam,
    native_step,
    read_counts,
    record_counts,
    train_venv,
)
from dev_lab.dev.trainprobe import probe, render
from dev_lab.dev.trainstack import OpenPull, guard
from dev_lab.dev.trialmerge import contains, rev, touched, trial
from dev_lab.dev.venvpath import running_interpreter
from dev_lab.dev.worktreeplace import home as worktree_home

__all__ = [
    'TRAIN_SUBJECT',
    'TRAIN_TABLE',
    'Member',
    'Train',
    'TrainRefused',
    'gate_run',
    'parse_resolution',
    'train_build',
    'train_guard',
    'train_lane',
    'train_show',
    'train_tree',
    'tree_first',
]

#: The subject of a member's merge into a train: the train's members are READ BACK from it (:func:`train_show`).
TRAIN_SUBJECT: Final = 'chore(merge): #{number} ({branch}) into train {name}'
_MEMBER: Final = re.compile(r'^chore\(merge\): #(?P<number>\d+) \((?P<branch>[^)\s]+)\) into train (?P<name>\S+)$')
#: ``[tool.dev_lab.train]``: ``records`` names the TOML holding each IR record's ``[record.<name>] producers =
#: [...], consumers = [...]`` (its directory is the schema whose frozen files are records), ``frozen_tests`` the test
#: paths every frozen batch runs (D327).
TRAIN_TABLE: Final = 'train'
_RECORDS: Final = '[tool.dev_lab.train] records = "<path of the TOML holding [record.<name>] producers/consumers>"'
_GIT_EXE: Final = shutil.which('git') or 'git'


class TrainRefused(RuntimeError):
    """A train step was refused; the message names the cause and its door."""


@dataclass(frozen=True)
class Member:
    """One member PR of a train: its number, its head branch, and the head commit merged."""

    number: int
    branch: str
    head: str
    #: The merge's MERGE-RESOLUTION-DECLARED lines, one per conflicted file (none for a clean merge).
    resolved: tuple[str, ...] = ()


@dataclass(frozen=True)
class Train:
    """A train as git holds it: its worktree and branch, the integration it targets, its members, what it touches."""

    name: str
    tree: Path
    branch: str
    integration: str
    members: tuple[Member, ...]
    touched: tuple[str, ...]
    #: The cargo counts recorded on the train head; ``None`` when it has no Rust workspace.
    cargo: CargoCounts | None = None


def _launch(
    command: Sequence[str], cwd: Path, stdin: str | None = None, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run *command* in *cwd* through the process door, its output captured as text."""
    return _door.run(
        list(command), cwd=cwd, input=stdin, capture_output=True, text=True, encoding='utf-8', errors='replace', env=env
    )


def tree_first(tree: Path) -> dict[str, str]:
    """The environment importing *tree*'s OWN ``src`` first (a reused venv's editable install is its donor's)."""
    return child_env({'PYTHONPATH': str(tree / 'src')})


def gate_run(command: Sequence[str], cwd: Path) -> int:
    """Run a gate *command* in the train tree *cwd*, the tree's own ``src`` first on the import path; its exit."""
    done = _launch(command, cwd, env=tree_first(cwd))
    if done.returncode:
        emit(done.stdout + done.stderr, err=True)
    return done.returncode


def _tree_git(tree: Path, *args: str, stdin: str | None = None) -> tuple[int, str]:
    done = _launch([_GIT_EXE, *args], tree, stdin)
    return done.returncode, (done.stdout if done.returncode == 0 else done.stderr).strip()


def train_tree(root: Path, name: str) -> Path:
    """The worktree of train *name*: ``train-<name>`` under the repository's worktree home (named for its task)."""
    trees = worktrees(root)
    if not trees:
        msg = f'git cannot read the worktrees of {root}: run from the repository'
        raise TrainRefused(msg)
    return worktree_home(trees[0][0].resolve()) / f'train-{name}'


def parse_resolution(spec: str) -> tuple[str, str]:
    """``<path>=<class>:<why>`` -> (path, its MERGE-RESOLUTION-DECLARED line); a malformed spec or class refused."""
    path, _, rest = spec.partition('=')
    cls, _, why = rest.partition(':')
    if not path or cls not in CLASSES or not why.strip():
        msg = f'--resolve {spec!r} is not <path>=<class>:<why> with a class of: {", ".join(sorted(CLASSES))}'
        raise TrainRefused(msg)
    return path, f'{path}: {cls} -- {why.strip()}'


def _message(name: str, member: Member, conflicts: Sequence[str], resolutions: Mapping[str, str]) -> str:
    subject = TRAIN_SUBJECT.format(number=member.number, branch=member.branch, name=name)
    return '\n\n'.join([subject, *(['\n'.join(resolutions[path] for path in conflicts)] if conflicts else [])])


def _undeclared(member: Member, files: Sequence[str], probed: str = '') -> TrainRefused:
    door = ' '.join(f'--resolve {path}=<class>:<why>' for path in files)
    return TrainRefused(
        f'train refused: #{member.number} conflicts in {", ".join(files)} with no declared resolution. '
        f'Door: {door} (classes: {", ".join(sorted(CLASSES))}), or build the largest clean set'
        + (f'\n{probed}' if probed else '')
    )


def _finish_pending(tree: Path, name: str, members: Sequence[Member], resolutions: Mapping[str, str]) -> None:
    """Commit the member merge a previous build left for its declared resolutions, once each file is resolved."""
    code, pending = _tree_git(tree, 'rev-parse', '--verify', '--quiet', 'MERGE_HEAD')
    if code:
        return
    member = next((one for one in members if one.head == pending), None)
    if member is None:
        msg = f'{tree} holds a merge of {pending[:12]}, no member of this train: finish or abort it there'
        raise TrainRefused(msg)
    if unmerged := _tree_git(tree, 'diff', '--name-only', '--diff-filter=U')[1].split():
        msg = f'#{member.number} still has unresolved {", ".join(unmerged)} in {tree}: resolve, git add, re-run build'
        raise TrainRefused(msg)
    conflicts = conflicted(tree, ['HEAD', pending])
    if missing := [path for path in conflicts if path not in resolutions]:
        raise _undeclared(member, missing)
    code, said = _tree_git(tree, 'commit', '-q', '-F', '-', stdin=_message(name, member, conflicts, resolutions))
    if code:
        msg = f'committing #{member.number} into train {name} failed: {said}'
        raise TrainRefused(msg)


def _merge(tree: Path, name: str, member: Member, resolutions: Mapping[str, str], probed: Callable[[], str]) -> None:
    """Merge *member* ``--no-ff``; a conflict is merged only when every file is declared, then left to resolve."""
    conflicts = trial(tree, 'HEAD', member.head).conflicts
    if missing := [path for path in conflicts if path not in resolutions]:
        raise _undeclared(member, missing, probed())
    code, said = _tree_git(tree, 'merge', '--no-ff', '-q', '-m', _message(name, member, (), {}), member.head)
    if not code:
        return
    if not conflicts:
        _tree_git(tree, 'merge', '--abort')
        msg = f'merging #{member.number} into train {name} failed: {said}'
        raise TrainRefused(msg)
    msg = (
        f'#{member.number} stopped for its declared resolutions: resolve {", ".join(conflicts)} in {tree} '
        f'(git add each), then re-run the same build'
    )
    raise TrainRefused(msg)


def _frozen_keys(tree: Path, *revs: str) -> frozenset[str]:
    """The ``[frozen]`` keys of ``freeze.toml`` at each of *revs*: the protected set is DERIVED, never listed."""
    keys: set[str] = set()
    for at in revs:
        code, text = _tree_git(tree, 'show', f'{at}:{frozen.FREEZE_FILE}')
        if code:
            continue
        try:
            keys |= set(frozen.parse(text).frozen) - {frozen.FREEZE_FILE}
        except ValueError as malformed:
            msg = f'train refused: {frozen.FREEZE_FILE} at {at} cannot be read: {malformed}'
            raise TrainRefused(msg) from malformed
    return frozenset(keys)


def train_guard(
    tree: Path, base: str, files: Sequence[str], *, frozen_batch: bool, check: Callable[[Path], None] = frozen.check
) -> tuple[str, ...]:
    """The frozen files *files* touch, refused without *frozen_batch*; a freeze change needs the user's receipt."""
    if not frozen.declared(tree):
        return ()
    keys = _frozen_keys(tree, base, 'HEAD')
    hits = tuple(sorted(f for f in files if any(f == key or f.startswith(key.rstrip('/') + '/') for key in keys)))
    if hits and not frozen_batch:
        msg = (
            f'train refused: {", ".join(hits)} frozen in {frozen.FREEZE_FILE}. Door: build a frozen batch with '
            '--frozen, which runs the D327 gate'
        )
        raise TrainRefused(msg)
    if hits or frozen.FREEZE_FILE in files:
        try:
            check(tree)
        except AssertionError as refused:
            msg = f'train refused: {refused}'
            raise TrainRefused(msg) from refused
    return hits


def _gate_commands(tree: Path, hits: Sequence[str]) -> list[tuple[list[str], Path]]:
    """The D327 gate of a frozen batch: the declared tests and each touched record's producers and consumers."""
    table = declared_table(tomllib.loads((tree / 'pyproject.toml').read_text(encoding='utf-8')), TRAIN_TABLE, {})
    records = table.get('records')
    if not isinstance(records, str):
        msg = f'frozen batch refused: {", ".join(hits)} changed and no records are declared (D327). Door: {_RECORDS}'
        raise TrainRefused(msg)
    declared = tomllib.loads((tree / records).read_text(encoding='utf-8')).get('record', {})
    tests = [str(one) for one in table.get('frozen_tests', [])]
    schema = PurePosixPath(records).parent
    for hit in (PurePosixPath(one) for one in hits):
        if hit.as_posix() == records or not hit.is_relative_to(schema):
            continue
        record = declared.get(hit.stem, {})
        if not record.get('producers'):
            msg = (
                f'frozen batch refused: {hit.with_suffix("")} changed and declares no producers (D327). '
                f'Door: add [record.{hit.stem}] producers = [...] to {records}'
            )
            raise TrainRefused(msg)
        tests += [*record['producers'], *record.get('consumers', [])]
    verify = [running_interpreter(), '-m', 'dev_lab.dev.verify', '--', *sorted(set(tests))]
    return [(verify, tree)] if tests else []


def _resolve(tree: Path, members: Sequence[tuple[int, str]]) -> list[Member]:
    resolved: list[Member] = []
    for number, branch in members:
        if (head := rev(tree, f'origin/{branch}')) is None:
            msg = f'#{number}: origin/{branch} names no commit. Door: python -m dev_lab.dev.netverb -- git fetch origin'
            raise TrainRefused(msg)
        resolved.append(Member(number, branch, head))
    return resolved


def _head_steps(
    tree: Path,
    seam: NativeSeam,
    cargo: Callable[[Path], tuple[CargoCounts | None, str]],
    gate: Sequence[tuple[list[str], Path]],
    run: Callable[[Sequence[str], Path], int],
) -> None:
    """On the train head: the native rebuild, cargo (its counts recorded), then the D327 *gate* commands."""
    why = native_step(tree, seam)
    counts, failed = (None, '') if why else cargo(tree)
    if counts is not None:
        record_counts(tree, counts)
    if why := why or failed:
        msg = f'train refused: {why}'
        raise TrainRefused(msg)
    for command, cwd in gate:
        if run(command, cwd):
            msg = f'frozen batch refused: `{" ".join(command)}` failed in {cwd} (D327). Door: fix the member, rebuild'
            raise TrainRefused(msg)


def train_build(
    root: Path,
    name: str,
    members: Sequence[tuple[int, str]],
    *,
    task: str,
    resolutions: Mapping[str, str],
    frozen_batch: bool = False,
    run: Callable[[Sequence[str], Path], int] = gate_run,
    make: Callable[[Path, str, str, str], str] | None = None,
    check: Callable[[Path], None] = frozen.check,
    native: NativeSeam | None = None,
    cargo: Callable[[Path], tuple[CargoCounts | None, str]] = cargo_counts,
    pulls: Sequence[OpenPull] = (),
) -> Train:
    """Compose train *name* from *members* ``(number, head branch)`` on origin's integration; re-run resumes it.

    Each member head is merged ``--no-ff`` in order (one already in the train is skipped); a conflicted file is merged
    only from its declared resolution, written in the merge-resolution grammar; then the frozen guard, the native
    rebuild by build identity, cargo test and clippy (counts recorded on the head) and, for a frozen batch, the D327
    gate on the train head. A member stacked on another open PR of *pulls* is refused first
    (:mod:`dev_lab.dev.trainstack`). *make* defaults to :func:`train_lane`. Raises :class:`TrainRefused` naming the
    cause and its door.
    """
    policy = load_policy(root)
    base = f'origin/{policy.integration}'
    tree = train_tree(root, name)
    seam = native or native_seam()
    maker = make or train_lane(seam)
    if not tree.exists() and not (made := maker(root, tree.name, f'pr/{task}/train-{name}', base)).startswith('made'):
        raise TrainRefused(made)
    resolved = _resolve(tree, members)
    if stacks := guard(tree, base, [(m.number, m.head) for m in resolved], pulls):
        msg = f'train refused (stacking guard):\n{stacks}'
        raise TrainRefused(msg)
    _finish_pending(tree, name, resolved, resolutions)

    def probed() -> str:
        found = probe(tree, rev(tree, base) or base, [(m.number, m.head) for m in resolved], integration=base)
        return render(found, len(resolved))

    for member in resolved:
        if not contains(tree, 'HEAD', member.head):
            _merge(tree, name, member, resolutions, probed)
    files = touched(tree, base, 'HEAD')
    hits = train_guard(tree, base, files, frozen_batch=frozen_batch, check=check)
    _head_steps(tree, seam, cargo, [] if not hits else _gate_commands(tree, hits), run)
    return train_show(root, name)


def train_show(root: Path, name: str) -> Train:
    """Train *name* as its worktree holds it: the members are read back from its merge subjects, never stored."""
    tree = train_tree(root, name)
    if not tree.exists():
        msg = f'no train {name} at {tree}. Door: python -m dev_lab.dev.forge train build {name} --task <slug> --pr <N>'
        raise TrainRefused(msg)
    integration = load_policy(tree).integration
    base = f'origin/{integration}'
    _, branch = _tree_git(tree, 'symbolic-ref', '--short', 'HEAD')
    _, listed = _tree_git(
        tree, 'log', '--first-parent', '--merges', '--reverse', '--format=%P%x00%B%x1e', f'{base}..HEAD'
    )
    members: list[Member] = []
    for entry in filter(None, (one.strip() for one in listed.split('\x1e'))):
        parents, _, message = entry.partition('\0')
        subject, *body = message.splitlines()
        if (found := _MEMBER.match(subject)) and found['name'] == name:
            lines = tuple(one for one in body if one.partition(': ')[2].split(' ', 1)[0] in CLASSES)
            members.append(Member(int(found['number']), found['branch'], parents.split()[1], lines))
    return Train(name, tree, branch, integration, tuple(members), touched(tree, base, 'HEAD'), read_counts(tree))


def train_lane(seam: NativeSeam) -> Callable[[Path, str, str, str], str]:
    """The train's worktree maker: the lane door with the venv step REUSING a lock-identical donor's environment."""
    return lambda root, name, branch, base: lane(root, name, branch, base, venv=train_venv(root, seam))

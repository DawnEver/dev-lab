"""THE TRAIN: ``forge train build/show/land`` -- N member PRs composed into ONE branch, landed as one.

``forge train`` with no verb is the automatic MERGE TRAIN of every ready PR (:mod:`dev_lab.dev.forgemergetrain`).

It COMPOSES what exists and adds only the ordering and the record; the record is git itself, never a file:

* ``build <name> --task T --pr N[=<branch>]... [--resolve <path>=<class>:<why>]... [--frozen]`` -- the worktree
  ``train-<name>`` (task-named, on a new ``pr/<task>/train-<name>``) cut from origin's DECLARED integration branch
  (:mod:`dev_lab.dev.lanepolicy`), each member head merged ``--no-ff`` in order. A conflicted file is merged only from
  its ``--resolve`` declaration (asked of :func:`dev_lab.dev.trialmerge.trial` before any merge), written in the
  MERGE-RESOLUTION-DECLARED grammar (:mod:`dev_lab.dev.mergeresolution`); the build then stops for the integrator to
  resolve the declared files, and the same build re-run commits and resumes. An undeclared conflict refuses, naming
  the door and the classes.
* THE GUARD is DERIVED from ``freeze.toml`` (:mod:`dev_lab.dev.frozen`), at the base and at the train head, never a
  list: a member touching a frozen path is refused without ``--frozen``, and a frozen batch or a change to
  ``freeze.toml`` must pass :func:`dev_lab.dev.frozen.check` (the user's consent receipt).
* THE D327 GATE of a frozen batch: ``cargo test --workspace`` in every workspace, then verify on the declared
  ``frozen_tests`` plus each touched record's producers and consumers, DECLARED once in
  ``[tool.dev_lab.train] records`` (a TOML of ``[record.<name>] producers = [...], consumers = [...]`` whose directory
  is the schema); a touched record declaring no producers refuses.
* ``show <name>`` -- the members READ BACK from their merge subjects (:data:`TRAIN_SUBJECT`).
* ``land <name> [--breakglass --reason R]`` -- push the train branch through the network door, open (or reuse) its
  PR into the declared integration with a GENERATED body, ask the forge's merge decision (or the break-glass wave);
  once origin's integration holds the train head, ``pr close-landed`` the members and, where ``[tool.dev_lab.branchset]
  prune_merged = true`` is declared (D324), LOSSLESS-DELETE every member branch and the train branch
  (:mod:`dev_lab.dev.branchdelete`), a refused branch said with its unlanded commits.
"""

from __future__ import annotations

import argparse
import shutil
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from lab_commons.log import emit

from dev_lab.dev import _forgetrain_land, forgemergetrain, frozen
from dev_lab.dev._forgetrain_model import (
    TRAIN_SUBJECT,
    Member,
    Train,
    TrainRefused,
    launch,
    train_show,
    train_tree,
    tree_git,
)
from dev_lab.dev.cargostep import workspaces_at
from dev_lab.dev.family import declared_table
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.mergeresolution import CLASSES, conflicted
from dev_lab.dev.scratchtree import lane
from dev_lab.dev.trialmerge import contains, rev, touched, trial
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'TRAIN_TABLE',
    'main',
    'parse_resolution',
    'train_build',
    'train_guard',
]

#: ``[tool.dev_lab.train]``: ``records`` names the TOML holding each IR record's ``[record.<name>] producers =
#: [...], consumers = [...]`` (its directory is the schema whose frozen files are records), ``frozen_tests`` the test
#: paths every frozen batch runs (D327).
TRAIN_TABLE: Final = 'train'
_RECORDS: Final = '[tool.dev_lab.train] records = "<path of the TOML holding [record.<name>] producers/consumers>"'
_CARGO: Final = shutil.which('cargo') or 'cargo'


def _gate_run(command: Sequence[str], cwd: Path) -> int:
    done = launch(command, cwd)
    if done.returncode:
        emit(done.stdout + done.stderr, err=True)
    return done.returncode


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


def _undeclared(member: Member, files: Sequence[str]) -> TrainRefused:
    door = ' '.join(f'--resolve {path}=<class>:<why>' for path in files)
    return TrainRefused(
        f'train refused: #{member.number} conflicts in {", ".join(files)} with no declared resolution. '
        f'Door: {door} (classes: {", ".join(sorted(CLASSES))})'
    )


def _finish_pending(tree: Path, name: str, members: Sequence[Member], resolutions: Mapping[str, str]) -> None:
    """Commit the member merge a previous build left for its declared resolutions, once each file is resolved."""
    code, pending = tree_git(tree, 'rev-parse', '--verify', '--quiet', 'MERGE_HEAD')
    if code:
        return
    member = next((one for one in members if one.head == pending), None)
    if member is None:
        msg = f'{tree} holds a merge of {pending[:12]}, no member of this train: finish or abort it there'
        raise TrainRefused(msg)
    if unmerged := tree_git(tree, 'diff', '--name-only', '--diff-filter=U')[1].split():
        msg = f'#{member.number} still has unresolved {", ".join(unmerged)} in {tree}: resolve, git add, re-run build'
        raise TrainRefused(msg)
    conflicts = conflicted(tree, ['HEAD', pending])
    if missing := [path for path in conflicts if path not in resolutions]:
        raise _undeclared(member, missing)
    code, said = tree_git(tree, 'commit', '-q', '-F', '-', stdin=_message(name, member, conflicts, resolutions))
    if code:
        msg = f'committing #{member.number} into train {name} failed: {said}'
        raise TrainRefused(msg)


def _merge(tree: Path, name: str, member: Member, resolutions: Mapping[str, str]) -> None:
    """Merge *member* ``--no-ff``; a conflict is merged only when every file is declared, then left to resolve."""
    conflicts = trial(tree, 'HEAD', member.head).conflicts
    if missing := [path for path in conflicts if path not in resolutions]:
        raise _undeclared(member, missing)
    code, said = tree_git(tree, 'merge', '--no-ff', '-q', '-m', _message(name, member, (), {}), member.head)
    if not code:
        return
    if not conflicts:
        tree_git(tree, 'merge', '--abort')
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
        code, text = tree_git(tree, 'show', f'{at}:{frozen.FREEZE_FILE}')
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
    """The D327 gate of a frozen batch: workspace cargo, the declared tests, each touched record's producers."""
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
    cargo = [([_CARGO, 'test', '--workspace'], tree / PurePosixPath(ws).parent) for ws in workspaces_at(tree, 'HEAD')]
    verify = [running_interpreter(), '-m', 'dev_lab.dev.verify', '--', *sorted(set(tests))]
    return [*cargo, *([(verify, tree)] if tests else [])]


def train_build(
    root: Path,
    name: str,
    members: Sequence[tuple[int, str]],
    *,
    task: str,
    resolutions: Mapping[str, str],
    frozen_batch: bool = False,
    run: Callable[[Sequence[str], Path], int] = _gate_run,
    make: Callable[[Path, str, str, str], str] = lane,
    check: Callable[[Path], None] = frozen.check,
) -> Train:
    """Compose train *name* from *members* ``(number, head branch)`` on origin's integration; re-run resumes it.

    Each member head is merged ``--no-ff`` in order (one already in the train is skipped); a conflicted file is merged
    only from its declared resolution, written in the merge-resolution grammar; then the frozen guard and, for a
    frozen batch, the D327 gate on the train head. Raises :class:`TrainRefused` naming the cause and its door.
    """
    policy = load_policy(root)
    base = f'origin/{policy.integration}'
    tree = train_tree(root, name)
    if not tree.exists() and not (made := make(root, tree.name, f'pr/{task}/train-{name}', base)).startswith('made'):
        raise TrainRefused(made)
    resolved: list[Member] = []
    for number, branch in members:
        if (head := rev(tree, f'origin/{branch}')) is None:
            msg = f'#{number}: origin/{branch} names no commit. Door: python -m dev_lab.dev.netverb -- git fetch origin'
            raise TrainRefused(msg)
        resolved.append(Member(number, branch, head))
    _finish_pending(tree, name, resolved, resolutions)
    for member in resolved:
        if not contains(tree, 'HEAD', member.head):
            _merge(tree, name, member, resolutions)
    files = touched(tree, base, 'HEAD')
    if hits := train_guard(tree, base, files, frozen_batch=frozen_batch, check=check):
        for command, cwd in _gate_commands(tree, hits):
            if run(command, cwd):
                msg = (
                    f'frozen batch refused: `{" ".join(command)}` failed in {cwd} (D327). Door: fix the member, rebuild'
                )
                raise TrainRefused(msg)
    return train_show(root, name)


def _render_train(train: Train) -> str:
    rows = [f'train {train.name}  {train.branch} -> {train.integration}  ({train.tree})']
    rows += [f'  #{one.number}  {one.branch}  {one.head[:12]}' for one in train.members]
    return '\n'.join([*rows, f'  touches {len(train.touched)} file(s)'])


def _members(root: Path, specs: Sequence[str], head_of: Callable[[int], str] | None) -> list[tuple[int, str]]:
    """``N`` or ``N=<branch>`` -> (number, head branch); a bare number's head is read from its PR on the forge."""
    found: list[tuple[int, str]] = []
    for spec in specs:
        number, _, branch = spec.partition('=')
        if not number.isdigit():
            msg = f'--pr {spec!r} is not N or N=<head branch>'
            raise TrainRefused(msg)
        if not branch:
            branch = head_of(int(number)) if head_of else client_for(root).pr_view(int(number)).head
        found.append((int(number), branch))
    return found


def main(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    head_of: Callable[[int], str] | None = None,
    doors: _forgetrain_land.LandDoors | None = None,
) -> int:
    """``forge train build <name> --task T --pr N [--pr N=<branch>]... [--resolve P=C:W]... [--frozen]`` | ``show``.

    Exit 0 built (or shown), 2 refused naming the door; ``land`` exits as :func:`land`.
    """
    if not argv or argv[0].startswith('-'):  # no verb: the merge train (D452)
        return forgemergetrain.main(argv, cwd=cwd)
    if list(argv[:1]) == ['land']:
        return _forgetrain_land.land_main(argv, cwd=cwd, doors=doors)
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forge train', description='compose a merge train')
    verbs = parser.add_subparsers(dest='verb', required=True)
    building = verbs.add_parser('build', help='merge member PRs into the train worktree; re-run resumes')
    building.add_argument('name')
    building.add_argument('--task', required=True, help='the task slug the train branch pr/<task>/train-<name> serves')
    building.add_argument('--pr', action='append', default=[], required=True, help='N, or N=<head branch>')
    building.add_argument('--resolve', action='append', default=[], help='<path>=<class>:<why> for a conflicted file')
    building.add_argument('--frozen', action='store_true', help='a frozen batch: run the D327 gate on the train head')
    verbs.add_parser('show', help='the train as its worktree holds it').add_argument('name')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        if args.verb == 'show':
            emit(_render_train(train_show(root, args.name)))
            return 0
        resolutions = dict(parse_resolution(one) for one in args.resolve)
        members = _members(root, args.pr, head_of)
        found = train_build(root, args.name, members, task=args.task, resolutions=resolutions, frozen_batch=args.frozen)
    except TrainRefused as refused:
        emit(f'[train] REFUSED: {refused}', err=True)
        return 2
    emit(_render_train(found))
    return 0

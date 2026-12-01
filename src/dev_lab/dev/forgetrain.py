"""THE TRAIN'S VERBS: ``forge train build/show/land`` -- N member PRs composed into ONE branch, landed as one.

``build`` and ``show`` are :mod:`dev_lab.dev.trainbuild` (the worktree on a reused lock-identical venv, the merges, the
guard, the native rebuild, cargo with its counts recorded, the D327 gate, the largest clean set on a conflict).

``land <name> [--breakglass --reason R]`` CLOSES THE LOOP (v1 #442 item 1, MERGE-OR-DELETE as a verb): push the train
branch through the network door, open (or reuse) its PR into the declared integration with a GENERATED body, ask the
forge's merge decision (or the break-glass wave); once origin's integration holds the train head, every member PR is
closed "landed via #N" (:func:`dev_lab.dev.prlanded.close_landed`); where ``[tool.dev_lab.branchset] prune_merged =
true`` is declared (D324), every member branch and the train branch are LOSSLESS-DELETED on origin
(:mod:`dev_lab.dev.branchdelete`), a refused branch said with its unlanded commits; and the LOCAL worktree, its
branch and its venv are reclaimed through the worktrees door (:func:`reclaim_local`): a reused donor venv is
unlinked first, never removed; the tree's own venv goes with the tree; the branch is deleted pinned to the landed head.
"""

from __future__ import annotations

import argparse
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev.branchdelete import delete
from dev_lab.dev.branchset import BranchSetNotDeclared, declared_branchset
from dev_lab.dev.checkout import git_out
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgebreakglass import merge_main
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgemergeready import NotMerged, ready
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgework import Client
from dev_lab.dev.native_session import current
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.prlanded import close_landed
from dev_lab.dev.trainbuild import Train, TrainRefused, parse_resolution, train_build, train_show, train_tree
from dev_lab.dev.trainlock import TrainBusy, hold, stop
from dev_lab.dev.trainstack import OpenPull
from dev_lab.dev.trialmerge import contains, rev
from dev_lab.dev.venvcurrent import unlink_env
from dev_lab.dev.venvpointer import POINTER, is_link
from dev_lab.dev.worktrees import remove

__all__ = ['LandDoors', 'land', 'land_doors', 'main', 'reclaim_local', 'train_body']

_GIT_EXE: Final = shutil.which('git') or 'git'


def _render_train(train: Train) -> str:
    rows = [f'train {train.name}  {train.branch} -> {train.integration}  ({train.tree})']
    rows += [f'  #{one.number}  {one.branch}  {one.head[:12]}' for one in train.members]
    rows += [f'  {train.cargo.line()}'] if train.cargo else []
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


def _open_pulls(root: Path) -> list[OpenPull]:
    """Every open PR of the forge as the stacking guard reads it: number, head commit, description."""
    return [
        OpenPull(pr.number, pr.head_sha or rev(root, f'origin/{pr.head}') or '', pr.body)
        for pr in pr_list(client_for(root))
    ]


def _left(root: Path, name: str) -> str:
    """The state a stopped train left: its merged members and any member merge in progress."""
    try:
        train = train_show(root, name)
    except TrainRefused:
        return f'train {name}: no worktree; nothing was merged'
    merged = ' '.join(f'#{one.number}' for one in train.members) or 'none'
    pending = rev(train.tree, 'MERGE_HEAD')
    tail = f'; a member merge of {pending[:12]} is IN PROGRESS in {train.tree}' if pending else ''
    return f'train {name}: merged {merged}{tail}. Door: re-run the same train build to resume'


def main(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    head_of: Callable[[int], str] | None = None,
    doors: LandDoors | None = None,
    pulls: Sequence[OpenPull] | None = None,
) -> int:
    """``forge train build|show|stop``: ``build <name> --task T --pr N[=<branch>]... [--resolve P=C:W]... [--frozen]``.

    Exit 0 built (or shown, or stopped), 2 refused naming the door; ``land`` exits as :func:`land`. *pulls* (the
    open PRs the stacking guard reads) defaults to the forge's listing.
    """
    if list(argv[:1]) == ['land']:
        return _land_main(argv, cwd=cwd, doors=doors)
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forge train', description='compose a merge train')
    verbs = parser.add_subparsers(dest='verb', required=True)
    building = verbs.add_parser('build', help='merge member PRs into the train worktree; re-run resumes')
    building.add_argument('name')
    building.add_argument('--task', required=True, help='the task slug the train branch pr/<task>/train-<name> serves')
    building.add_argument('--pr', action='append', default=[], required=True, help='N, or N=<head branch>')
    building.add_argument('--resolve', action='append', default=[], help='<path>=<class>:<why> for a conflicted file')
    building.add_argument('--frozen', action='store_true', help='a frozen batch: run the D327 gate on the train head')
    verbs.add_parser('show', help='the train as its worktree holds it').add_argument('name')
    verbs.add_parser('stop', help='kill the running train`s process tree and say the state it left')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        if args.verb == 'stop':
            return stop(root, say=emit, state=lambda name: _left(root, name))
        if args.verb == 'show':
            emit(_render_train(train_show(root, args.name)))
            return 0
        resolutions = dict(parse_resolution(one) for one in args.resolve)
        members = _members(root, args.pr, head_of)
        listed = _open_pulls(root) if pulls is None else pulls
        with hold(root, args.name, train_tree(root, args.name)):
            found = train_build(
                root, args.name, members, task=args.task, resolutions=resolutions, frozen_batch=args.frozen,
                pulls=listed,
            )  # fmt: skip
    except (TrainRefused, TrainBusy) as refused:
        emit(f'[train] REFUSED: {refused}', err=True)
        return 2
    emit(_render_train(found))
    return 0


@dataclass(frozen=True)
class LandDoors:
    """The forge and git doors ``train land`` composes; :func:`land_doors` wires the real ones."""

    #: Publish the train branch from its tree: ``''``, or the remedy of the failed push.
    push: Callable[[Path, str], str]
    #: The open PR whose head is the branch, or ``None``.
    pull_of: Callable[[str], int | None]
    #: Open a PR ``(head branch, base, title, body)``; its number.
    open_pr: Callable[[str, str, str, str], int]
    #: Ask the forge to merge PR N (a non-empty reason: inside the break-glass wave); the line it said.
    merge: Callable[[int, str], str]
    fetch: Callable[[Path], None]
    #: Close the member PRs whose heads landed (prlanded's ancestor criterion), "landed via #N" (the train PR, the
    #: second argument); 0 when every one closed.
    close_landed: Callable[[Sequence[int], int], int]
    #: LOSSLESS-DELETE the branches (branchdelete judges containment); 0 when every one was deleted.
    delete: Callable[[Sequence[str]], int]
    #: ``[tool.dev_lab.branchset] prune_merged``: landing deletes the landed branches only where it is declared.
    prune_merged: bool
    #: Reclaim the train's LOCAL worktree, branch and venv at the landed head (:func:`reclaim_local`); 0 when all went.
    reclaim: Callable[[Train, str], int]


def train_body(train: Train) -> str:
    """The train PR's GENERATED body: each member with its merged head and its declared resolutions."""
    rows = [f'Merge train `{train.name}` into `{train.integration}`, built by `forge train build`.', '', 'Members:']
    for one in train.members:
        rows.append(f'- #{one.number} `{one.branch}` at {one.head}')
        rows += [f'  - {line}' for line in one.resolved]
    rows += ['', f'Train head: {train.cargo.line()}.'] if train.cargo else []
    return '\n'.join([*rows, '', f'Touches {len(train.touched)} file(s).'])


def land(root: Path, name: str, doors: LandDoors, *, reason: str = '', say: Callable[[str], None] = emit) -> int:
    """``train land``: publish train *name*, open (or reuse) its PR into the DECLARED integration, ask the merge.

    Once origin's integration holds the train head: close the member PRs "landed via #N", then -- where
    ``prune_merged`` is declared (D324) -- LOSSLESS-DELETE every member branch and the train branch on origin, then
    reclaim the local worktree, branch and venv. Exit 0 landed and cleaned, 3 the PR is open but not merged yet
    (re-run once it merges), 1 a member PR, a branch or the local tree was refused (each said, naming why).
    """
    train = train_show(root, name)
    if not train.members:
        msg = f'train {name} holds no member merge. Door: python -m dev_lab.dev.forge train build {name} ...'
        raise TrainRefused(msg)
    if bad := [one.branch for one in train.members if one.number <= 0]:
        msg = f'train {name}: {", ".join(bad)} carry no PR number; nothing was closed. Door: rebuild with --pr N'
        raise TrainRefused(msg)
    if rev(train.tree, 'MERGE_HEAD') is not None:
        msg = f'train {name} has a member merge in progress in {train.tree}: finish it with the same train build'
        raise TrainRefused(msg)
    head = rev(train.tree, 'HEAD') or ''
    if why := doors.push(train.tree, train.branch):
        msg = f'{train.branch} was not published: {why}'
        raise TrainRefused(msg)
    number = doors.pull_of(train.branch)
    if number is None:
        title = f'chore(merge): train {name} (' + ' '.join(f'#{one.number}' for one in train.members) + ')'
        number = doors.open_pr(train.branch, train.integration, title, train_body(train))
    if not isinstance(number, int) or number <= 0:
        msg = (
            f'train {name}: the forge named no train PR number ({number!r}); nothing was merged or closed. Door: re-run'
        )
        raise TrainRefused(msg)
    say(f'[train] #{number}: {doors.merge(number, reason)}')
    doors.fetch(train.tree)
    on = f'origin/{train.integration}'
    late = [f'#{m.number}' for m in train.members if not contains(train.tree, on, m.head)]
    if late or not contains(train.tree, on, head):
        say(f'[train] #{number} is not on {on} yet ({" ".join(late) or "the train head"}): nothing closed; re-run')
        return 3
    unclosed = doors.close_landed([one.number for one in train.members], number)
    undeleted = 0
    if doors.prune_merged:
        undeleted = doors.delete([*(one.branch for one in train.members), train.branch])
    else:
        say('[train] origin branches kept: the repo declares no [tool.dev_lab.branchset] prune_merged = true (D324)')
    unreclaimed = doors.reclaim(train, head)
    return 1 if unclosed or undeleted or unreclaimed else 0


def reclaim_local(root: Path, train: Train, head: str, *, say: Callable[[str], None]) -> int:
    """Reclaim the landed train's worktree through the worktrees door, then its local branch pinned at *head*.

    A ``.venv`` that is a link (a reused donor's environment) is unlinked first, so the donor is never touched; a venv
    the tree built is inside it and goes with it. 0 when the tree and the branch are gone, else 1, each said.
    """
    if is_link(link := train.tree / POINTER):
        unlink_env(link)
    removed, line = remove(root, train.tree.name, quiet_s=0)
    say(f'[train] {line}')
    if not removed:
        return 1
    if git_out(root, 'update-ref', '-d', f'refs/heads/{train.branch}', head) is None:
        say(f'[train] local branch {train.branch} kept: it no longer points at the landed head {head[:12]}')
        return 1
    say(f'[train] local branch {train.branch} deleted at {head[:12]}')
    return 0


def land_doors(root: Path, client: Client) -> LandDoors:
    """The real doors: the network door's push, the forge's PR verbs, prlanded, branchdelete (LOSSLESS-DELETE)."""

    def push(tree: Path, branch: str) -> str:
        report = run_network_verb([_GIT_EXE, 'push', 'origin', f'HEAD:refs/heads/{branch}'], cwd=tree)
        return '' if report.ok else report.remedy

    def merge(number: int, why: str) -> str:
        if why:
            return f'break-glass merge exited {merge_main([str(number), "--reason", why], cwd=root, client=client)}'
        try:
            return ready(root, client, number)
        except NotMerged as refused:
            return str(refused)

    try:
        prune = declared_branchset(root).prune_merged
    except BranchSetNotDeclared:
        prune = False
    session = current()

    def say(line: str) -> None:
        emit(line)

    return LandDoors(
        push=push,
        pull_of=lambda branch: next((pr.number for pr in pr_list(client) if pr.head == branch), None),
        open_pr=lambda head, base, title, body: client.pr_create(title, body, head=head, base=base, draft=False).number,
        merge=merge,
        fetch=fetch_origin,
        close_landed=lambda numbers, via: close_landed(
            root, client, numbers, session=session, fetch=fetch_origin, say=say, via=via
        ),
        delete=lambda branches: delete(root, branches, client=client, session=session, fetch=fetch_origin, say=say),
        prune_merged=prune,
        reclaim=lambda train, head: reclaim_local(root, train, head, say=say),
    )


def _land_main(argv: Sequence[str], *, cwd: Path | None = None, doors: LandDoors | None = None) -> int:
    """``forge train land <name> [--breakglass --reason R]``: exit as :func:`land`, 2 refused naming the door."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forge train land', description='land a merge train')
    parser.add_argument('verb', choices=['land'])
    parser.add_argument('name')
    parser.add_argument('--breakglass', action='store_true', help='EMERGENCY: merge inside the open break-glass wave')
    parser.add_argument('--reason', default='', help='--breakglass: why the forge merge flow cannot be used')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    if args.breakglass != bool(args.reason.strip()):
        emit('[train] REFUSED: --breakglass and --reason "<why>" go together', err=True)
        return 2
    try:
        with hold(root, args.name, train_tree(root, args.name)):
            return land(root, args.name, doors or land_doors(root, client_for(root)), reason=args.reason.strip())
    except (TrainRefused, TrainBusy) as refused:
        emit(f'[train] REFUSED: {refused}', err=True)
        return 2
    except (ForgeCallFailed, OSError) as failed:
        emit(f'[train] {failed}', err=True)
        return 1

"""``forge train land``: publish a built train, open its PR into the declared integration, merge, then prune."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from lab_commons.log import emit

from dev_lab.dev._forgetrain_model import (
    GIT_EXE,
    Train,
    TrainRefused,
    train_show,
)
from dev_lab.dev.branchdelete import delete
from dev_lab.dev.branchset import BranchSetNotDeclared, declared_branchset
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
from dev_lab.dev.trialmerge import contains, rev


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
    #: Close the member PRs whose heads landed (prlanded's ancestor criterion); 0 when every one closed.
    close_landed: Callable[[Sequence[int]], int]
    #: LOSSLESS-DELETE the branches (branchdelete judges containment); 0 when every one was deleted.
    delete: Callable[[Sequence[str]], int]
    #: ``[tool.dev_lab.branchset] prune_merged``: landing deletes the landed branches only where it is declared.
    prune_merged: bool


def train_body(train: Train) -> str:
    """The train PR's GENERATED body: each member with its merged head and its declared resolutions."""
    rows = [f'Merge train `{train.name}` into `{train.integration}`, built by `forge train build`.', '', 'Members:']
    for one in train.members:
        rows.append(f'- #{one.number} `{one.branch}` at {one.head}')
        rows += [f'  - {line}' for line in one.resolved]
    return '\n'.join([*rows, '', f'Touches {len(train.touched)} file(s).'])


def land(root: Path, name: str, doors: LandDoors, *, reason: str = '', say: Callable[[str], None] = emit) -> int:
    """``train land``: publish train *name*, open (or reuse) its PR into the DECLARED integration, ask the merge.

    Once origin's integration holds the train head: close the member PRs, then -- where ``prune_merged`` is declared
    (D324) -- LOSSLESS-DELETE every member branch and the train branch. Exit 0 landed and pruned, 3 the PR is open but
    not merged yet (re-run once it merges), 1 a member PR or branch was refused (each said, naming why).
    """
    train = train_show(root, name)
    if not train.members:
        msg = f'train {name} holds no member merge. Door: python -m dev_lab.dev.forge train build {name} ...'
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
    say(f'[train] #{number}: {doors.merge(number, reason)}')
    doors.fetch(train.tree)
    if not contains(train.tree, f'origin/{train.integration}', head):
        say(f'[train] #{number} is not on {train.integration} yet: re-run train land {name} once it merges')
        return 3
    unclosed = doors.close_landed([one.number for one in train.members])
    if not doors.prune_merged:
        say('[train] branches kept: the repo declares no [tool.dev_lab.branchset] prune_merged = true (D324)')
        return 1 if unclosed else 0
    undeleted = doors.delete([*(one.branch for one in train.members), train.branch])
    return 1 if unclosed or undeleted else 0


def land_doors(root: Path, client: Client) -> LandDoors:
    """The real doors: the network door's push, the forge's PR verbs, prlanded, branchdelete (LOSSLESS-DELETE)."""

    def push(tree: Path, branch: str) -> str:
        report = run_network_verb([GIT_EXE, 'push', 'origin', f'HEAD:refs/heads/{branch}'], cwd=tree)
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
        close_landed=lambda numbers: close_landed(root, client, numbers, session=session, fetch=fetch_origin, say=say),
        delete=lambda branches: delete(root, branches, client=client, session=session, fetch=fetch_origin, say=say),
        prune_merged=prune,
    )


def land_main(argv: Sequence[str], *, cwd: Path | None = None, doors: LandDoors | None = None) -> int:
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
        return land(root, args.name, doors or land_doors(root, client_for(root)), reason=args.reason.strip())
    except TrainRefused as refused:
        emit(f'[train] REFUSED: {refused}', err=True)
        return 2
    except (ForgeCallFailed, OSError) as failed:
        emit(f'[train] {failed}', err=True)
        return 1

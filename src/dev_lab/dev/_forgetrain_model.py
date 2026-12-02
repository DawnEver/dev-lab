"""A merge train as git holds it: its members read back from their merge subjects, its tree, its refusal.

Shared by :mod:`dev_lab.dev.forgetrain` (build/show) and its landing (:mod:`dev_lab.dev._forgetrain_land`).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.checkout import worktrees
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.mergeresolution import CLASSES
from dev_lab.dev.trialmerge import touched
from dev_lab.dev.worktreeplace import home as worktree_home

#: The subject of a member's merge into a train: the train's members are READ BACK from it (:func:`train_show`).
TRAIN_SUBJECT: Final = 'chore(merge): #{number} ({branch}) into train {name}'
MEMBER: Final = re.compile(r'^chore\(merge\): #(?P<number>\d+) \((?P<branch>[^)\s]+)\) into train (?P<name>\S+)$')
GIT_EXE: Final = shutil.which('git') or 'git'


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


def launch(command: Sequence[str], cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run *command* in *cwd* through the process door, its output captured as text."""
    return _door.run(
        list(command), cwd=cwd, input=stdin, capture_output=True, text=True, encoding='utf-8', errors='replace'
    )


def tree_git(tree: Path, *args: str, stdin: str | None = None) -> tuple[int, str]:
    done = launch([GIT_EXE, *args], tree, stdin)
    return done.returncode, (done.stdout if done.returncode == 0 else done.stderr).strip()


def train_tree(root: Path, name: str) -> Path:
    """The worktree of train *name*: ``train-<name>`` under the repository's worktree home (named for its task)."""
    trees = worktrees(root)
    if not trees:
        msg = f'git cannot read the worktrees of {root}: run from the repository'
        raise TrainRefused(msg)
    return worktree_home(trees[0][0].resolve()) / f'train-{name}'


def train_show(root: Path, name: str) -> Train:
    """Train *name* as its worktree holds it: the members are read back from its merge subjects, never stored."""
    tree = train_tree(root, name)
    if not tree.exists():
        msg = f'no train {name} at {tree}. Door: python -m dev_lab.dev.forge train build {name} --task <slug> --pr <N>'
        raise TrainRefused(msg)
    integration = load_policy(tree).integration
    base = f'origin/{integration}'
    _, branch = tree_git(tree, 'symbolic-ref', '--short', 'HEAD')
    _, listed = tree_git(
        tree, 'log', '--first-parent', '--merges', '--reverse', '--format=%P%x00%B%x1e', f'{base}..HEAD'
    )
    members: list[Member] = []
    for entry in filter(None, (one.strip() for one in listed.split('\x1e'))):
        parents, _, message = entry.partition('\0')
        subject, *body = message.splitlines()
        if (found := MEMBER.match(subject)) and found['name'] == name:
            lines = tuple(one for one in body if one.partition(': ')[2].split(' ', 1)[0] in CLASSES)
            members.append(Member(int(found['number']), found['branch'], parents.split()[1], lines))
    return Train(name, tree, branch, integration, tuple(members), touched(tree, base, 'HEAD'))

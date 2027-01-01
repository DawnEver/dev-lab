"""What merging one commit into another WOULD do, read from git objects alone -- no checkout, no index.

ONE READING, THREE CALLERS. The integration tick asks it of every child branch against the
integration branch, ``forge sync`` asks it before it touches the owner's tree, and ``integrate promote``
asks whether the trunk can fast-forward. Each question is a pure read of the object store:

* :func:`trial` -- ``git merge-tree --write-tree`` (git >= 2.38): how far *head* is behind *base*,
  and whether their merge is clean or which files conflict. Nothing is written but loose objects.
* :func:`contains` -- whether *tip* is already an ancestor of *target* (merged, or promotable).
* :func:`merged_at` -- the first commit of *target* whose history brought *tip* in.
* :func:`present` and :func:`unmerged` -- the same questions asked of MANY commits in ONE git process each:
  a git spawn on a large Windows repo costs seconds, so a caller judging every open PR must not spawn per PR
  (#1196: one walk per PR ate ``forge pr create``'s 900 s deadline).

A caller may bound each read by its own *timeout_s* (``forge pr create``'s advice does, #1923: that local walk
must not spend the network verb's deadline); the default is the family's git bound.

FETCH-FREE, the caller's half: every ref named here must already be in the local object store -- but
:func:`hold_head`, which fetches one absent commit by exact sha through the bounded network verb.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.netverb import run_network_verb

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

__all__ = [
    'HeadAbsent',
    'Trial',
    'contains',
    'forks',
    'hold_head',
    'merged_at',
    'present',
    'reach',
    'rev',
    'same_tree',
    'shares_unmerged',
    'touched',
    'trial',
    'unmerged',
]

#: ``git merge-tree --write-tree`` exits 1 for a merge with conflicts; anything else non-zero is an error.
_CONFLICTED: Final = 1


@dataclass(frozen=True)
class Trial:
    """*head* against *base*: commits of *base* it lacks, and the files their merge would conflict in."""

    behind: int
    conflicts: tuple[str, ...]
    #: The merged tree git wrote (conflict markers included when not clean).
    tree: str = ''

    @property
    def clean(self) -> bool:
        """Whether the merge would complete without a conflict."""
        return not self.conflicts


def _git(
    root: Path, *args: str, stdin: str | None = None, timeout_s: float = _GIT_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    return _door.run(
        [_GIT, *args],
        cwd=root,
        input=stdin if stdin is not None else '',
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout_s,
        check=False,
    )


def rev(root: Path, ref: str, *, timeout_s: float = _GIT_TIMEOUT_S) -> str | None:
    """The commit *ref* names in *root*, or ``None`` when it names none."""
    done = _git(root, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}', timeout_s=timeout_s)
    return done.stdout.strip() if done.returncode == 0 else None


def same_tree(root: Path, sha: str) -> tuple[str, ...]:
    """Commit *sha*, then each parent of it that holds the very tree *sha* holds."""
    done = _git(root, 'rev-parse', f'{sha}^{{commit}}', f'{sha}^@')
    if done.returncode != 0:
        msg = f'cannot read commit {sha} in {root}: {done.stderr.strip()}'
        raise ValueError(msg)
    found = done.stdout.split()
    trees = _git(root, 'rev-parse', *(f'{one}^{{tree}}' for one in found)).stdout.split()
    return tuple(one for one, tree in zip(found, trees, strict=True) if tree == trees[0])


def trial(root: Path, base: str, head: str) -> Trial:
    """Merge *base* into *head* in the object store only; raises when git cannot answer at all."""
    behind = _git(root, 'rev-list', '--count', f'{head}..{base}')
    if behind.returncode != 0:
        msg = f'cannot compare {head} with {base} in {root}: {behind.stderr.strip()}'
        raise ValueError(msg)
    done = _git(root, 'merge-tree', '--write-tree', '--name-only', '--no-messages', head, base)
    if done.returncode not in {0, _CONFLICTED}:
        msg = f'git merge-tree could not merge {base} into {head}: {done.stderr.strip()}'
        raise ValueError(msg)
    lines = done.stdout.splitlines()
    files = tuple(line for line in lines[1:] if line.strip())
    conflicts = files if done.returncode == _CONFLICTED else ()
    return Trial(behind=int(behind.stdout.strip()), conflicts=conflicts, tree=lines[0].strip() if lines else '')


def present(root: Path, shas: Iterable[str], *, timeout_s: float = _GIT_TIMEOUT_S) -> frozenset[str]:
    """The commits among *shas* this object store holds, read in one ``git cat-file --batch-check``."""
    asked = list(dict.fromkeys(shas))
    if not asked:
        return frozenset()
    lines = ''.join(f'{sha}\n' for sha in asked)
    done = _git(root, 'cat-file', '--batch-check=%(objectname) %(objecttype)', stdin=lines, timeout_s=timeout_s)
    held = {line.split()[0] for line in done.stdout.splitlines() if line.endswith(' commit')}
    return frozenset(sha for sha in asked if sha in held)


class HeadAbsent(subprocess.CalledProcessError):
    """A commit this checkout lacks and could not fetch: a local git read failed, never a forge verdict."""

    def __init__(self, sha: str, cause: str) -> None:
        """Commit *sha* is absent from the checkout; *cause* is what its fetch said."""
        super().__init__(128, ('hold_head', sha), stderr=cause)
        self.sha = sha

    def __str__(self) -> str:
        """The cause and the real door: the box's fetch of origin, or the remote -- never the verdict's producer."""
        return (
            f'commit {self.sha[:12]} is absent and its fetch failed ({self.stderr or "origin did not serve it"}), '
            f'so its declaration cannot be read and the forge verdict was not judged -- door: the judging box '
            f'fetching origin (python -m dev_lab.dev.netverb -- git fetch origin {self.sha}) or the remote serving it '
            '(VERDICTS-FROM-THE-FORGE)'
        )


def hold_head(root: Path, sha: str) -> None:
    """Return once *root*'s object store holds commit *sha*, fetched from ``origin`` by exact sha when absent.

    A verdict is judged by the declaration AT its commit (``pyproject.toml``: parts and policy), read from the local
    object store; a box whose checkout never fetched the head read nothing and exit 128 (a consumer PR, 2026-12-15).
    The fetch is the bounded network verb; :class:`HeadAbsent` when the commit is still absent, naming why.
    """
    try:
        if present(root, (sha,)):
            return
        report = run_network_verb(
            ['git', 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', 'origin', sha], cwd=root
        )
        if present(root, (sha,)):
            return
        cause = report.attempts[-1].output.strip()[-300:] if report.attempts else 'no attempt ran'
    except (OSError, subprocess.SubprocessError) as failed:
        cause = str(failed)
    raise HeadAbsent(sha, cause)


def unmerged(
    root: Path, heads: Iterable[str], tip: str, *, timeout_s: float = _GIT_TIMEOUT_S
) -> dict[str, tuple[str, ...]]:
    """Every commit some of *heads* reaches and *tip* does not, mapped to its parents: ONE walk for all heads."""
    revs = ''.join(f'{head}\n' for head in dict.fromkeys(heads)) + f'--not\n{tip}\n'
    done = _git(root, 'rev-list', '--parents', '--stdin', stdin=revs, timeout_s=timeout_s)
    if done.returncode != 0:
        msg = f'cannot walk the open heads against {tip} in {root}: {done.stderr.strip()}'
        raise ValueError(msg)
    return {sha: tuple(parents) for sha, *parents in (line.split() for line in done.stdout.splitlines() if line)}


def reach(graph: Mapping[str, tuple[str, ...]], start: str) -> frozenset[str]:
    """The commits of *graph* (an :func:`unmerged` reading) reachable from *start*, itself included."""
    seen: set[str] = set()
    todo = [start] if start in graph else []
    while todo:
        if (sha := todo.pop()) not in seen:
            seen.add(sha)
            todo.extend(parent for parent in graph[sha] if parent in graph)
    return frozenset(seen)


def forks(root: Path, heads: Iterable[str], tip: str, *, timeout_s: float = _GIT_TIMEOUT_S) -> dict[str, str]:
    """``git merge-base <tip> <head>`` for every one of *heads* this store holds, from ONE :func:`unmerged` walk.

    A head *tip* already holds is its own fork. Otherwise its fork is the one commit of *tip*'s history its unmerged
    commits stand on; a head standing on SEVERAL (a merge from integration in between) is left out, since the best
    of them needs git's own merge-base -- the caller asks that one alone.
    """
    asked = list(dict.fromkeys(heads))
    have = present(root, asked, timeout_s=timeout_s)
    held = [head for head in asked if head in have]
    graph = unmerged(root, held, tip, timeout_s=timeout_s) if held else {}
    found: dict[str, str] = {}
    for head in held:
        if head not in graph:
            found[head] = head
            continue
        edge = {parent for sha in reach(graph, head) for parent in graph[sha] if parent not in graph}
        if len(edge) == 1:
            found[head] = edge.pop()
    return found


def contains(root: Path, target: str, tip: str) -> bool:
    """Whether *tip* is an ancestor of (or equal to) *target*."""
    return _git(root, 'merge-base', '--is-ancestor', tip, target).returncode == 0


def shares_unmerged(root: Path, head: str, other: str, tip: str) -> bool:
    """Whether *head* holds a commit of *other* that *tip* does not: *head* is STACKED on *other*.

    Read off the merge bases, so it holds however far either side moved after the cut. The one owner of
    the stack question for ONE pair (the forge's auto-sync); the PR advice judges every open PR at once
    (:func:`unmerged`).
    """
    bases = _git(root, 'merge-base', '--all', head, other).stdout.split()
    return any(not contains(root, tip, base) for base in bases)


def touched(root: Path, base: str, head: str) -> tuple[str, ...]:
    """The repo-relative files *head* changes against its merge base with *base* (``git diff base...head``)."""
    done = _git(root, 'diff', '--name-only', '--no-renames', f'{base}...{head}')
    if done.returncode != 0:
        msg = f'cannot diff {head} against {base} in {root}: {done.stderr.strip()}'
        raise ValueError(msg)
    return tuple(line for line in done.stdout.splitlines() if line.strip())


def merged_at(root: Path, target: str, tip: str) -> str | None:
    """The oldest commit on *target*'s first-parent line that holds *tip* -- its merge, or *tip* itself."""
    if not contains(root, target, tip):
        return None
    line = _git(root, 'rev-list', '--first-parent', target).stdout.split()
    if (found := rev(root, tip)) in line:
        return found
    after = _git(root, 'rev-list', '--first-parent', '--ancestry-path', '--reverse', f'{tip}..{target}').stdout.split()
    return after[0] if after else None

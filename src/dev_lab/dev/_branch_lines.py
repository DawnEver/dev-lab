"""The lines of one ``branchset`` run: said the moment each is decided, counted at the end, announced first.

Every wall teaches (measured 2026-12-02, v1: 52 worktrees and 337 branches on a store where one ancestry check took
8-10 s): a door that judges silently for an hour and prints at the end reads as a door that did nothing.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

from dev_lab.dev.branchcensus import short_refs
from dev_lab.dev.checkout import git_out, origin_branches, worktrees

__all__ = ['BranchLines', 'branch_summary', 'drop_tag', 'header']


@dataclasses.dataclass
class BranchLines:
    """The branch lines of one run: appended to the run's output, said at once, kept for the summary."""

    out: list[str]
    say: Callable[[str], None] | None
    said: list[str] = dataclasses.field(default_factory=list[str])

    def append(self, line: str) -> None:
        """Record *line* and say it."""
        self.out.append(line)
        self.said.append(line)
        if self.say:
            self.say(line)


def branch_summary(lines: tuple[str, ...]) -> str:
    """``summary  branches <verdict> <n>, ...`` over the branch and fate lines of a run, by their first word."""
    counts: dict[str, int] = {}
    for line in lines:
        word = line.split(maxsplit=1)[0] if line.strip() else ''
        counts[word] = counts.get(word, 0) + 1
    shown = ', '.join(f'{word} {n}' for word, n in sorted(counts.items())) or 'none judged'
    return f'summary  branches {shown}'


def header(root: Path, verb: str = 'branchset --apply') -> str:
    """What ``--apply`` is about to judge, said before the first (slow) git verdict."""
    trees = len(worktrees(root) or ((root, ''),)) - 1
    local, remote = short_refs(root, 'refs/heads/') or (), origin_branches(root, protected=frozenset({'HEAD'})) or ()
    return (
        f'{verb} {root}: {trees} linked worktree(s), {len(local)} local and {len(remote)} origin '
        f'branch(es); each is printed as it is decided (removed/deleted, or kept with why), then a summary'
    )


def drop_tag(root: Path, name: str, holders: tuple[str, ...], *, deletable: bool) -> str:
    """A parked ``archive/*`` tag: deleted when merged (fresh ancestry, pinned sha), else listed to MERGE."""
    ref = f'refs/tags/{name}'
    sha = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}') or '').strip()
    if not deletable or not sha:
        return f'kept     tag     {name}  (unmerged: merge it into a declared branch, then delete the tag)'
    if not any(git_out(root, 'merge-base', '--is-ancestor', sha, h) is not None for h in holders):
        return f'kept     tag     {name}  (ancestry re-check failed)'
    tag_sha = (git_out(root, 'rev-parse', '--verify', '--quiet', ref) or '').strip()
    done = git_out(root, 'update-ref', '-d', ref, tag_sha) is not None
    hint = f'(human, if pushed: git push origin --delete refs/tags/{name})'
    return f'{"deleted " if done else "FAILED  "} tag     {name}  {hint}'

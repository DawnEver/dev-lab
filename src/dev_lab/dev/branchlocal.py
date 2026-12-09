"""THE LOCAL BRANCH DELETE door: ``python -m dev_lab.dev.branchdelete --local [--apply]``.

Wall 2026-11-25 (a user-ruled cleanup of ~170 landed local branches across the family): no local door knew the
rule and spared the live lanes -- ``branchset --apply`` also reclaims worktrees, ``branchprune`` acts on origin.
This one touches LOCAL refs only and nothing else:

* a local branch is DELETABLE when its tip is an ancestor of ``origin/<integration>`` (the repo's REGISTERED
  integration branch, :func:`dev_lab.dev.lanepolicy.load_policy`; none when undeclared), of any ``origin/pr/*``
  head, or of a ref the caller declares with ``--contained-in`` -- every commit on it is held there;
* never one checked out in any worktree, one matching a ``--keep`` glob, nor the trunk or integration branch;
* a dry run LISTS (the default); ``--apply`` deletes each pinned to the sha it was judged at
  (``update-ref -d <ref> <sha>``), so a branch that moved in between is kept.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev.branchset import checked_out
from dev_lab.dev.checkout import git_out
from dev_lab.dev.lanepolicy import load_policy

__all__ = ['ALWAYS_KEPT', 'integration_ref', 'main', 'reclaim_gone', 'sweep_local']

#: Local branches never deleted by this door, whatever contains them.
ALWAYS_KEPT: Final = ('main', 'integrate/main')


def _contained(root: Path, sha: str, holders: Sequence[str]) -> str:
    """The first of *holders* whose history holds *sha*; ``''`` when none does."""
    return next((ref for ref in holders if git_out(root, 'merge-base', '--is-ancestor', sha, ref) is not None), '')


def integration_ref(root: Path) -> str | None:
    """``refs/remotes/origin/<integration>`` for *root*'s registered integration branch; ``None`` when undeclared."""
    try:
        return f'refs/remotes/origin/{load_policy(root).integration}'
    except OSError, ValueError:
        return None


def _holders(root: Path, contained_in: Sequence[str]) -> tuple[str, ...]:
    listed = git_out(root, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin/pr/') or ''
    ref = integration_ref(root)
    found = [ref] if ref and git_out(root, 'rev-parse', '--verify', '--quiet', ref) else []
    return (*found, *listed.split(), *contained_in)


def _judged(root: Path, keep: Sequence[str], contained_in: Sequence[str]) -> list[tuple[str, str, str, str]]:
    """``(verdict, branch, sha, why)`` for every local branch; verdict ``deletable`` or ``kept``."""
    busy = checked_out(root)
    holders = _holders(root, contained_in)
    listed = git_out(root, 'for-each-ref', '--format=%(refname:short) %(objectname)', 'refs/heads/') or ''
    rows = []
    for line in listed.splitlines():
        branch, _, sha = line.partition(' ')
        if branch in ALWAYS_KEPT or any(fnmatchcase(branch, glob) for glob in keep):
            rows.append(('kept', branch, sha, 'keep'))
        elif branch in busy:
            rows.append(('kept', branch, sha, 'checked out in a worktree'))
        elif holder := _contained(root, sha, [ref for ref in holders if ref not in {branch, f'refs/heads/{branch}'}]):
            rows.append(('deletable', branch, sha, f'contained in {holder}'))
        else:
            rows.append(('kept', branch, sha, 'commits only here -- fold or discard'))
    return rows


def reclaim_gone(root: Path, branch: str, integration: str, say: Callable[[str], None]) -> bool | None:
    """Delete the local *branch* whose origin copy is gone when ``origin/<integration>`` contains it; the line said.

    Proof first (``merge-base --is-ancestor``), then a delete pinned to the proved sha; a head with commits of its
    own, or one checked out in a worktree (named), is kept with why. True deleted, False kept, None: no local branch.
    """
    sha = (git_out(root, 'rev-parse', '--verify', '--quiet', f'refs/heads/{branch}') or '').strip()
    if not sha:
        return None
    held = f'refs/remotes/origin/{integration}'
    trees = git_out(root, 'for-each-ref', '--format=%(worktreepath)', f'refs/heads/{branch}') or ''
    if tree := trees.strip():
        why = f'checked out in the worktree {tree}'
    elif git_out(root, 'merge-base', '--is-ancestor', sha, held) is None:
        ahead = (git_out(root, 'rev-list', '--count', sha, '--not', held) or '?').strip()
        why = f'{ahead} commit(s) not on {integration}'
    elif git_out(root, 'update-ref', '-d', f'refs/heads/{branch}', sha) is None:
        why = f'it moved since {sha[:12]} was judged'
    else:
        say(f'{branch}: not on origin; local deleted at {sha[:12]} -- held by origin/{integration}')
        return True
    say(f'{branch}: not on origin; local kept -- {why}')
    return False


def sweep_local(
    root: Path, *, keep: Sequence[str] = (), contained_in: Sequence[str] = (), apply: bool = False
) -> tuple[str, ...]:
    """One line per local branch; with *apply*, delete the deletable ones pinned to their judged sha."""
    lines = []
    for judged, branch, sha, reason in _judged(root, keep, contained_in):
        verdict, why = judged, reason
        if judged == 'deletable' and apply:
            gone = git_out(root, 'update-ref', '-d', f'refs/heads/{branch}', sha) is not None
            verdict, why = ('deleted', reason) if gone else ('kept', f'moved since judged; {reason}')
        lines.append(f'{verdict:<9} {branch}  {sha[:10]}  ({why})')
    return tuple(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.branchdelete --local [--apply] [--keep GLOB]... [--contained-in REF]...``.

    The LOCAL door, entered through :mod:`dev_lab.dev.branchdelete`; origin deletes stay ``branchprune``.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.branchdelete', description=main.__doc__)
    parser.add_argument('--local', action='store_true', required=True, help='local branches only (required)')
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--apply', action='store_true', help='delete; without it the door only lists')
    parser.add_argument('--keep', action='append', default=[], metavar='GLOB', help='never delete a match')
    parser.add_argument(
        '--contained-in', action='append', default=[], metavar='REF', help='also a holder, beside origin'
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else list(argv))
    for line in sweep_local(args.root, keep=args.keep, contained_in=args.contained_in, apply=args.apply):
        emit(line)
    return 0

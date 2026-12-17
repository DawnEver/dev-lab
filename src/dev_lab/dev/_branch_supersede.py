"""SUPERSEDED-BRANCHES-PRUNED (user ruling D217, 2026-12-13): a branch a landed re-land replaced goes without words.

A re-land -- content re-done on today's code in a new PR -- names each branch it replaces on a body line
``Supersedes: <branch>`` (exact name, one a line). Once that PR is MERGED, the landed sweep
(:mod:`dev_lab.dev._branch_sweep`) and the landing cleanup (:mod:`dev_lab.dev.landingfolds`) judge the branch landed
(:func:`superseded`), and its delete passes the pre-push ``lossless-delete`` row by a one-shot
:func:`~dev_lab.dev.deletejudge.grant` (:func:`push_verdict`); the record names ``superseded by #N``. A line on an
unmerged PR supersedes nothing, an open PR head and a rescue branch are never taken here, and every other unlanded
branch still needs the user's words (MERGE-OR-DELETE). Its sibling fact, every patch already on the trunk, is
:func:`dev_lab.dev.deletejudge.patch_landed`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.checkout import git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict, grant

if TYPE_CHECKING:
    from dev_lab.dev._forge_records import PullRequest

__all__ = ['LANDED', 'push_verdict', 'superseded', 'superseded_by', 'supersedes_list']

#: The verdict class a superseded branch is counted under in the sweep's summary (not a record kind).
LANDED: Final = 'landed (superseded)'
#: A ``Supersedes: <branch>`` body line, one branch a line; horizontal space only, so an empty line names nothing.
_SUPERSEDES: Final = re.compile(
    r'^[^\S\n]*supersedes[^\S\n]*:[^\S\n]*(?P<branch>\S+)[^\S\n]*$', re.IGNORECASE | re.MULTILINE
)


def supersedes_list(body: str) -> frozenset[str]:
    """The branches a PR *body* names on its ``Supersedes: <branch>`` lines (exact names; none: the empty set)."""
    return frozenset(found['branch'] for found in _SUPERSEDES.finditer(body or ''))


def superseded_by(closed: Iterable[PullRequest]) -> dict[str, int]:
    """``{branch: the newest MERGED PR of *closed* whose body supersedes it}``."""
    merged = sorted((pr for pr in closed if pr.merged), key=lambda pr: pr.number)
    return {name: pr.number for pr in merged for name in supersedes_list(pr.body)}


def superseded(
    root: Path, name: str, by: Mapping[str, int], opened: Collection[str]
) -> tuple[str, str, Verdict] | None:
    """``(LANDED, '', verdict)`` when a merged PR of *by* supersedes origin's *name*; ``None`` otherwise.

    Never an open PR head (*opened*), a rescue branch (D533) or a branch this clone does not hold.
    """
    number = by.get(name)
    if number is None or name in opened or 'rescue' in name.lower():
        return None
    sha = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{name}^{{commit}}') or '').strip()
    return (LANDED, '', Verdict(name, sha, container=f'superseded by #{number}', superseded=number)) if sha else None


def push_verdict(root: Path, found: Verdict, push: Callable[[Path, str, str], str]) -> str:
    """*push* the delete of judged *found*; a superseded branch's under a one-shot grant for exactly its sha."""
    if not found.superseded:
        return push(root, found.branch, found.sha)
    with grant(root, found.branch, found.sha):
        return push(root, found.branch, found.sha)


__provenance__ = ('original',)

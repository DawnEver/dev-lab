"""The heads a PR's verdict may stand on: its head, then each earlier head reached through catch-up merges only.

A catch-up merge (integration merged into a PR head, by ``forge sync`` or break-glass ``--queue``) adds none of the
author's change, so a verdict measured at the head before it still judges that change (#1372 item 5, user ruling
D452: catching up never demands a fresh per-head verdict). The walk stops at the first commit that is not such a
merge, so an author commit after the verified head is never covered.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev.checkout import git_out

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['verified_heads']

#: The most catch-up merges walked back from a head: a branch is caught up a handful of times, never hundreds.
MAX_CATCHUPS: Final = 32
#: A merge commit has two parents: the head it merged into and the integration commit it took.
_MERGE_PARENTS: Final = 2


def verified_heads(root: Path, head: str, base: str) -> tuple[str, ...]:
    """*head*, then each first parent reached through merges whose other parent *base* (at ``origin``) holds."""
    found = [head]
    tip = git_out(root, 'rev-parse', '--verify', '--quiet', f'refs/remotes/origin/{base}')
    if not tip:
        return tuple(found)
    sha = head
    for _ in range(MAX_CATCHUPS):
        parents = (git_out(root, 'rev-list', '--parents', '-n', '1', sha) or '').split()[1:]
        if (
            len(parents) != _MERGE_PARENTS
            or git_out(root, 'merge-base', '--is-ancestor', parents[1], tip.strip()) is None
        ):
            break
        sha = parents[0]
        found.append(sha)
    return tuple(found)

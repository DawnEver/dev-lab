"""The merge a failed ``forge sync`` step left in the checkout: aborted when it is only the step's own, else named.

#1861 (a consumer, 2026-12-03): a merge step timed out, left ``MERGE_HEAD`` and a staged index, and the refusal said
"rerun" -- which the next sync refuses on that very merge. :func:`settle` reads the state instead. A merge that is
ONLY what the step staged -- no unmerged path, the worktree equal to the index, the index tree the one the merge
itself writes (``git merge-tree --write-tree``) -- is the step's own, so it is aborted and rerunning is the door.
Anything else (a conflict, a hand edit, a staged path the merge does not bring) is the owner's work: it is never
aborted, and the refusal names the merge ref and the files with both doors -- finish it or ``git merge --abort``.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Final

__all__ = ['STEP_FAILED', 'Git', 'pending', 'settle']

#: The rule a failed sync step is refused under (``docs-src/dev/refusals.md``).
STEP_FAILED: Final = 'SYNC-STEP-FAILED'


#: The one git runner a caller hands in (``(root, *args) -> CompletedProcess``), so this owner adds no second one.
Git = Callable[..., subprocess.CompletedProcess[str]]


def _names(git: Git, root: Path, *args: str) -> list[str]:
    return [line for line in git(root, *args).stdout.splitlines() if line]


def pending(git: Git, root: Path) -> str | None:
    """The sha of the merge *root* holds uncommitted (``MERGE_HEAD``), else ``None``."""
    found = git(root, 'rev-parse', '-q', '--verify', 'MERGE_HEAD')
    return found.stdout.strip() if found.returncode == 0 else None


def _own(git: Git, root: Path, unmerged: list[str], edited: list[str]) -> bool:
    """Whether the index is exactly what merging ``MERGE_HEAD`` into HEAD stages, with nothing resolved or edited."""
    if unmerged or edited:
        return False
    written = git(root, 'write-tree')
    merged = git(root, 'merge-tree', '--write-tree', 'HEAD', 'MERGE_HEAD')
    return written.returncode == 0 and merged.returncode == 0 and written.stdout.split() == merged.stdout.split()[:1]


def settle(
    git: Git, root: Path, ref: str | None, failed: str, *, fix: str = 'fix what the cause names', detail: str = ''
) -> str:
    """Abort the merge *root* holds when it is only the step's own, else leave it; the refusal either way.

    *ref* is the ref the step merged (``None`` when the step is not known); *failed* says how the step failed, and
    *fix* is the door's first half when the merge was aborted (rerunning follows it); *detail* (the step's own
    error) ends the cause.
    """
    sha = pending(git, root) or ''
    named = f'{ref} ({sha[:10]})' if ref else sha[:10]
    unmerged = _names(git, root, 'diff', '--name-only', '--diff-filter=U')
    edited = _names(git, root, 'diff', '--name-only')
    if _own(git, root, unmerged, edited):
        git(root, 'merge', '--abort')
        cause = f'git merge {ref or sha[:10]} was NOT committed ({failed}) and was aborted, nothing in it edited'
        cause += f' ({detail})' if detail else ''
        return f'{STEP_FAILED}: {cause}\nDoor: {fix}, then rerun forge sync'
    staged = _names(git, root, 'diff', '--cached', '--name-only')
    held = [
        f'conflicted: {", ".join(unmerged)}' if unmerged else '',
        f'edited after staging: {", ".join(edited)}' if edited else '',
        f'staged: {", ".join(staged)}' if staged else '',
    ]
    cause = f'a step failed ({failed}) and left the merge of {named} uncommitted, NOT aborted, holding work: ' + (
        '; '.join(item for item in held if item) or 'nothing listed'
    )
    cause += f' ({detail})' if detail else ''
    door = (
        'finish it -- resolve each file, git add <paths>, then git commit with one merge-resolution line per '
        "conflicted file ('<path>: <class> -- <why>', MERGE-RESOLUTION-DECLARED) -- or drop it with git merge --abort"
    )
    return f'{STEP_FAILED}: {cause}\nDoor: {door}'


# split from forgesync at the module-size band: a failed step's pending merge (#1861, 2026-12-03)
__provenance__ = ('original',)

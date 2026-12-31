"""UNTRACKED FILES A TOOL MADE, which are nobody's work whatever the branch ignores.

A branch older than its repository's ignore rows shows them as untracked, so landed worktrees were kept as unlanded
work: 10 of one repository's 12 on 2026-12-31, each for an install's metadata or the editor settings the kit writes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import vscodesettings

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['tool_made']


def tool_made(tree: Path, path: str) -> bool:
    """Whether untracked *path* of *tree* is an install's metadata, coverage data, or the kit's editor settings."""
    if path == '.coverage' or any(part.endswith('.egg-info') for part in path.split('/')[:-1]):
        return True
    return path == vscodesettings.RELATIVE.as_posix() and vscodesettings.only_managed(tree, tree / path)


# ORIGINAL: 2026-12-31, a cleanup of landed worktrees stopped at the tools' own files
__provenance__ = ('original',)

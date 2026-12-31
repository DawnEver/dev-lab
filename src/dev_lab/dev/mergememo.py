"""WHAT A MERGE COMMIT CONFLICTED ON IS REMEMBERED: its parents never change, so git's answer never does.

Judging one pull request asked ``git merge-tree`` for every merge its branch ever made: 103 calls and 119 s of the 250
one judgment took (2026-12-31), again on every tick, for every open pull request. The memo lies in the repository's own
git directory, beside the objects it speaks of, and is only ever a saving: absent or unreadable, git is asked.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.compute.durable import durable_text

from dev_lab.dev.checkout import git_out

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['MergeMemo']

_NAME: Final = 'dev-lab-merge-conflicts.json'


@dataclass
class MergeMemo:
    """Merge sha -> the files its parents conflict on, kept at *path* (``None``: this process only)."""

    path: Path | None = None
    rows: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    fresh: bool = False

    @classmethod
    def of(cls, root: Path) -> MergeMemo:
        """The memo of *root*'s repository, shared by all its worktrees."""
        common = (git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') or '').strip()
        if not common:
            return cls()
        path = Path(common) / _NAME
        try:
            rows = json.loads(path.read_text(encoding='utf-8'))
        except OSError, ValueError:
            rows = {}
        return cls(path, cast('dict[str, list[str]]', rows) if isinstance(rows, dict) else {})

    def recall(self, sha: str, ask: Callable[[], tuple[str, ...]]) -> tuple[str, ...]:
        """The conflicts of merge *sha*, by *ask* the first time."""
        if sha not in self.rows:
            self.rows[sha], self.fresh = list(ask()), True
        return tuple(self.rows[sha])

    def save(self) -> None:
        """Write the memo back when it learned anything; a refused write costs the next judgment the same calls."""
        if self.path is not None and self.fresh:
            with contextlib.suppress(OSError):
                durable_text(self.path, json.dumps(self.rows, sort_keys=True))


# ORIGINAL: 2026-12-31, half of a merge judgment recomputed what cannot change
__provenance__ = ('original',)

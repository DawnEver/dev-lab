"""A reclaim pass REMEMBERS each worktree's KEEP verdict and re-judges only a tree whose inputs changed.

Measured 2026-12-07 on a workstation (a family repository: 163 worktrees, a degraded disk): one tree's landed check
cost ``git cherry`` 45-59 s against ONE holder, its clean check (``diff HEAD`` + ``ls-files --others``) ~6 s, and
every git spawn ~1 s of wall time while using almost no CPU -- so a pass that re-judged every tree on every clock tick
decided about 24 trees in 13 minutes and never reached the rest.

A verdict depends only on the tree's HEAD, its index and the holder tips it was judged against, so :func:`key` is
``<HEAD sha>|<index mtime_ns>|<holder tips>``, read WITHOUT a git call per tree: the tree's ``.git`` file names its
git directory, whose ``HEAD`` names a branch whose sha comes from ONE batched ``for-each-ref`` (:func:`branch_tips`).
Only KEEP verdicts are remembered (a removal is always re-judged fresh), so a stale entry can only keep a tree longer,
never lose one: a revert of uncommitted edits leaves the key unchanged and the tree kept until its next commit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from dev_lab.dev.checkout import git_out

__all__ = ['Memo', 'branch_tips', 'key']


def branch_tips(root: Path, refs: tuple[str, ...] = ()) -> dict[str, str]:
    """``{refname: sha}`` for every local branch and each of *refs*, in ONE git call; ``{}`` when git cannot answer."""
    out = git_out(root, 'for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads/', *refs) or ''
    return dict(line.split(' ', 1) for line in out.splitlines() if ' ' in line)


def _git_dir(tree: Path) -> Path | None:
    dot = tree / '.git'
    try:
        if dot.is_dir():
            return dot
        text = dot.read_text(encoding='utf-8').strip()
    except OSError:
        return None
    if not text.startswith('gitdir:'):
        return None
    found = Path(text.removeprefix('gitdir:').strip())
    return found if found.is_absolute() else (tree / found).resolve()


def key(tree: Path, tips: dict[str, str], holders: tuple[str, ...]) -> str:
    """The inputs of *tree*'s verdict as one string; ``''`` when they cannot be read (then nothing is remembered)."""
    where = _git_dir(tree)
    if where is None:
        return ''
    try:
        head = (where / 'HEAD').read_text(encoding='utf-8').strip()
        index = (where / 'index').stat().st_mtime_ns
    except OSError:
        return ''
    sha = tips.get(head.removeprefix('ref:').strip(), '') if head.startswith('ref:') else head
    if not sha:
        return ''
    return f'{sha}|{index}|{",".join(tips.get(h, h) for h in holders)}'


@dataclass
class Memo:
    """Remembered KEEP verdicts ``{space:tree: [key, reason]}``, loaded from and saved to *path* (``None``: none)."""

    path: Path | None = None
    rows: dict[str, list[str]] = field(default_factory=dict[str, list[str]])

    @classmethod
    def load(cls, path: Path) -> Memo:
        """The memo saved at *path*; empty when absent or unreadable."""
        try:
            rows = json.loads(path.read_text(encoding='utf-8'))
        except OSError, ValueError:
            rows = {}
        return cls(path, cast('dict[str, list[str]]', rows) if isinstance(rows, dict) else {})

    def recall(self, space: str, tree: Path, stamp: str) -> str | None:
        """The KEEP reason remembered for *tree* under *stamp*, else ``None`` (judge it)."""
        row = self.rows.get(f'{space}:{tree}')
        return row[1] if stamp and isinstance(row, list) and row[:1] == [stamp] and len(row) > 1 else None

    def remember(self, space: str, tree: Path, stamp: str, reason: str) -> None:
        """Remember *reason* for *tree* under *stamp*; a removable tree (no reason) is forgotten."""
        if stamp and reason:
            self.rows[f'{space}:{tree}'] = [stamp, reason]
        else:
            self.rows.pop(f'{space}:{tree}', None)

    def save(self) -> None:
        """Write the memo back (atomically); a write the OS refuses only costs the next pass a re-judgment."""
        if self.path is None:
            return
        part = self.path.with_name(self.path.name + '.part')
        try:
            part.write_text(json.dumps(self.rows, sort_keys=True), encoding='utf-8')
            part.replace(self.path)
        except OSError:
            part.unlink(missing_ok=True)


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

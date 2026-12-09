"""What a retention rule returns, and the path reads every rule shares (split from :mod:`dev_lab.dev.retentionplan`)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

__all__ = ['Doomed', 'age', 'entries', 'run_tree']


@dataclass(frozen=True)
class Doomed:
    """One path the policy proved unreferenced, the rule that proved it, and how it goes."""

    path: Path
    rule: str
    rotate: bool = False
    keep: tuple[tuple[Path, Path], ...] = ()  # (round stream, kept file): kept before the path goes
    idle_hours: float | None = None  # re-checked at removal: touched within it, the path is kept (became active)
    if_empty: bool = False  # removed only if empty at removal: a sha's directory once its parts and tree went
    pack: bool = False  # packed into ONE ``<path>.tar`` beside it, then removed: a cited tree costs one file


def age(path: Path, now: datetime) -> timedelta:
    return now - datetime.fromtimestamp(path.lstat().st_mtime, UTC)


def entries(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.is_dir() else []


def run_tree(root: Path, sha: str) -> Path:
    """A sha's test run tree, ``<root>/runs/<sha>/tree`` (:func:`lab_commons.hpc.layout.run_tree`)."""
    return root / 'runs' / sha / 'tree'

"""What a retention rule returns, and the path reads every rule shares (split from :mod:`dev_lab.dev.retentionplan`)."""

from __future__ import annotations

import sys
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO

from lab_commons.hpc.records import kept_text

from dev_lab.dev.diskusage import remove_tree

if sys.platform != 'win32':
    import fcntl

__all__ = ['BuildLock', 'Doomed', 'age', 'entries', 'remove', 'run_tree']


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
    guard: Path | None = None  # the flock a build holds beside it: held at removal, the path is kept (B92)


def age(path: Path, now: datetime) -> timedelta:
    return now - datetime.fromtimestamp(path.lstat().st_mtime, UTC)


def entries(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.is_dir() else []


def run_tree(root: Path, sha: str) -> Path:
    """A sha's test run tree, ``<root>/runs/<sha>/tree`` (:func:`lab_commons.hpc.layout.run_tree`)."""
    return root / 'runs' / sha / 'tree'


def remove(doomed: Doomed) -> None:
    """*doomed* gone as its rule says: its kept streams written first, packed, rotated, or removed."""
    for source, target in doomed.keep:
        if text := kept_text(source):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8')
    if doomed.pack:
        _pack(doomed.path)
    if doomed.rotate:
        doomed.path.replace(doomed.path.with_name(doomed.path.name + '.1'))
    elif doomed.path.is_dir() and not doomed.path.is_symlink():
        remove_tree(doomed.path)
    else:
        doomed.path.unlink(missing_ok=True)


def _pack(tree: Path) -> None:
    """*tree* as ONE ``<tree>.tar`` beside it, written whole before it is renamed into place (then *tree* goes)."""
    part = tree.with_name(f'{tree.name}.tar.part')
    with tarfile.open(part, 'w') as tar:
        tar.add(tree, arcname=tree.name)
    part.replace(tree.with_name(f'{tree.name}.tar'))


class BuildLock:
    """Hold *lock* -- the flock a cargo build takes beside its target -- exclusive, never waiting, while its path goes.

    ``with BuildLock(lock) as free``: ``False`` while a build holds it, so the path is in use and is kept (B92). No
    lock file, or a host with no ``fcntl`` (retention runs on the cluster's login host), holds nothing: ``True``.
    """

    def __init__(self, lock: Path | None) -> None:
        self.lock = lock
        self._handle: IO[str] | None = None

    def __enter__(self) -> bool:
        if sys.platform == 'win32':
            return True
        if self.lock is None or not self.lock.is_file():
            return True
        handle = self.lock.open('a', encoding='utf-8')
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def __exit__(self, *_exc: object) -> None:
        if sys.platform == 'win32':
            return
        if self._handle is not None:
            fcntl.flock(self._handle, fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None

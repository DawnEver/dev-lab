"""What a retention rule returns, and the path reads every rule shares (split from :mod:`dev_lab.dev.retentionplan`)."""

from __future__ import annotations

import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from lab_commons.hpc.records import kept_text

from dev_lab.dev.diskusage import remove_tree

__all__ = ['SLIM_FROM', 'Doomed', 'age', 'cached_bytes', 'entries', 'fat', 'idle_for', 'remove', 'run_tree']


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
    slim: bool = False  # a packed tree rewritten without its caches (:func:`slimmed`), never deleted
    guard: Path | None = None  # the flock a build holds beside it: held at removal, the path is kept (B92)


def age(path: Path, now: datetime) -> timedelta:
    return now - datetime.fromtimestamp(path.lstat().st_mtime, UTC)


def entries(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.is_dir() else []


def run_tree(root: Path, sha: str) -> Path:
    """A sha's test run tree, ``<root>/runs/<sha>/tree`` (:func:`lab_commons.hpc.layout.run_tree`)."""
    return root / 'runs' / sha / 'tree'


def idle_for(tree: Path, now: datetime) -> timedelta:
    """How long since *tree* was last touched: itself, its ``.lab-ci``, or any stream directory in it."""
    lab = tree / '.lab-ci'
    return min(age(path, now) for path in [tree, *([lab, *entries(lab)] if lab.is_dir() else [])])


def remove(doomed: Doomed) -> None:
    """*doomed* gone as its rule says: its kept streams written first, packed, rotated, or removed."""
    kept: dict[Path, str] = {}
    for source, target in doomed.keep:  # several rounds in flight go into one file, each under its own header
        kept[target] = kept.get(target, '') + kept_text(source)
    for target, text in kept.items():
        if text:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8')
    if doomed.slim:
        _slim(doomed.path)
        return
    if doomed.pack:
        _pack(doomed.path)
    if doomed.rotate:
        doomed.path.replace(doomed.path.with_name(doomed.path.name + '.1'))
    elif doomed.path.is_dir() and not doomed.path.is_symlink():
        remove_tree(doomed.path)
    else:
        doomed.path.unlink(missing_ok=True)


#: Where every tool and build cache of a checkout lives (user ruling 2026-11-24), below its root.
CACHES: Final = 'output/cache'


def _pack(tree: Path) -> None:
    """*tree* as ONE ``<tree>.tar`` beside it, written whole before it is renamed into place (then *tree* goes).

    Without its :data:`CACHES`: a build makes them again and nobody diagnoses a failure from them. Measured 2026-12-24
    on a verification account, they were 16.7 GB of one 21 GB tree whose logs are 0.1 GB; packed for 30 days, such
    trees filled the account's byte quota while its files stood at half of theirs.
    """
    part = tree.with_name(f'{tree.name}.tar.part')
    with tarfile.open(part, 'w') as tar:
        tar.add(tree, arcname=tree.name, filter=lambda one: None if _is_cache(one.name) else one)
    part.replace(tree.with_name(f'{tree.name}.tar'))


#: A packed tree from this many bytes on is looked into for caches (:func:`fat`); a lean one is mostly far below it.
SLIM_FROM: Final = 1024**3
#: Beside a packed tree still that large without its caches: it is not looked into again.
_SLIMMED: Final = '.retention-slimmed'


def _is_cache(name: str) -> bool:
    """Whether the archive member *name* (``<tree>/...``) is of the tree's :data:`CACHES`."""
    inside = name.partition('/')[2]
    return inside == CACHES or inside.startswith(f'{CACHES}/')


def fat(pack: Path) -> bool:
    """Whether the packed tree *pack* is large enough to hold caches and was not slimmed yet.

    Packs written before 2026-12-24 took the caches in: measured 2026-12-25, 434 of them held 726 GiB of a 1000 GB
    quota, and the account took no new work.
    """
    return pack.is_file() and pack.stat().st_size >= SLIM_FROM and not pack.with_name(_SLIMMED).exists()


def cached_bytes(pack: Path) -> int:
    """The bytes the packed tree *pack* spends on its caches, read from the member headers alone."""
    with tarfile.open(pack) as tar:
        return sum(one.size for one in tar if _is_cache(one.name))


def _slim(pack: Path) -> None:
    """*pack* without its caches, every other member as it was; written whole before it takes the old one's place."""
    part = pack.with_name(f'{pack.name}.part')
    with tarfile.open(pack) as old, tarfile.open(part, 'w') as new:
        for one in old:
            if not _is_cache(one.name):
                new.addfile(one, old.extractfile(one) if one.isreg() else None)
    part.replace(pack)
    if pack.stat().st_size >= SLIM_FROM:
        pack.with_name(_SLIMMED).touch()

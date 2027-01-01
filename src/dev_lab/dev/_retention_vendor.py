"""WHAT A VENDOR PROGRAM COMPUTED OUTLIVES ITS RUN -- held apart before a tree or a pack of it goes.

A stored result names the vendor program that made it (``Record.program``, :mod:`lab_commons.compute.store`): it needs
that program's license to be made again, and nothing on the account says whether the archive holds it yet. So before
retention removes or rewrites anything of ``runs/<sha>``, every such result in it goes into ``runs/<sha>/``
:data:`HELD`, under the name it has in the tree, and no rule ever names that file (integrator D292). Whoever archives
it removes it.
"""

from __future__ import annotations

import json
import os
import tarfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev._accountruns import STORE, VENDOR_RECORD, vendor_results

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = ['HELD', 'PACKED', 'hold', 'vendor_computed']

#: Beside a run's parts: the results in it a vendor program computed.
HELD: Final = 'vendor-results.tar'
#: A run's packed tree, one file beside its parts.
PACKED: Final = 'tree.tar'


def _run_of(path: Path) -> Path | None:
    """The ``runs/<sha>`` *path* is or lies in."""
    return next((one for one in (path, *path.parents) if one.parent.name == 'runs'), None)


def _stores(run: Path, path: Path) -> Iterator[Path]:
    """The result store of *run*'s tree, when removing *path* takes it along."""
    store = run / 'tree' / STORE
    if store.is_dir() and (path == store or path in store.parents):
        yield store


def _packed_results(pack: Path) -> list[str]:
    """The directory, inside the tar, of each result a vendor program computed."""
    found: list[str] = []
    with tarfile.open(pack) as tar:
        for one in tar:
            inside = PurePosixPath(one.name)
            if not one.isfile() or inside.name != VENDOR_RECORD or f'/{STORE}/' not in f'/{one.name}':
                continue
            stream = tar.extractfile(one)
            try:
                record: dict[str, Any] = json.loads(stream.read()) if stream is not None else {}
                if record.get('program'):
                    found.append(str(inside.parent))
            except ValueError, AttributeError:  # no record
                continue
    return found


def _packs(run: Path, path: Path) -> list[Path]:
    """The packed tree of *run*, when removing or rewriting *path* takes its results along."""
    pack = run / PACKED
    return [pack] if path in (run, pack) and pack.is_file() else []


def vendor_computed(path: Path) -> list[str]:
    """The results a vendor program computed that go with *path*, named as in the tree."""
    run = _run_of(path)
    if run is None:
        return []
    found = [one.relative_to(run).as_posix() for store in _stores(run, path) for one in vendor_results(store)]
    return [*found, *(name for pack in _packs(run, path) for name in _packed_results(pack))]


def _result_of(member: tarfile.TarInfo) -> str:
    """The directory the file *member* lies in, as a result is named; a directory is of none."""
    return str(PurePosixPath(member.name).parent) if member.isfile() else ''


def _copy(source: Path, into: tarfile.TarFile, wanted: Callable[[tarfile.TarInfo], bool]) -> None:
    """Every *wanted* member of the tar *source*, as it is, written to *into*."""
    with tarfile.open(source) as old:
        for one in old:
            if wanted(one):
                into.addfile(one, old.extractfile(one) if one.isfile() else None)


def hold(path: Path) -> int:
    """Put what :func:`vendor_computed` names of *path* into the run's :data:`HELD`, whole; how many it holds new."""
    run, names = _run_of(path), vendor_computed(path)
    if run is None or not names:
        return 0
    target, part = run / HELD, run / f'{HELD}.part'
    have: set[str] = set()
    if target.is_file():
        with tarfile.open(target) as old:
            have = set(old.getnames())
    fresh = [name for name in names if f'{name}/{VENDOR_RECORD}' not in have]
    if not fresh:
        return 0
    with part.open('wb') as raw:
        with tarfile.open(fileobj=raw, mode='w') as new:
            if have:
                _copy(target, new, lambda _one: True)
            for name in fresh:
                if (run / name).is_dir():
                    new.add(run / name, arcname=name)
            for pack in _packs(run, path):
                _copy(pack, new, lambda one: _result_of(one) in fresh and not (run / one.name).exists())
        raw.flush()
        os.fsync(raw.fileno())  # on disk before anything it was copied from goes
    part.replace(target)
    return len(fresh)


# ORIGINAL: 2027-01-01, a vendor program's results are held apart before their run's tree goes (integrator D292)
__provenance__ = ('original',)

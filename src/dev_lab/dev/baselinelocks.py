"""WHICH LOCK SERVES A BASELINE -- the declared locks of a repo, each with its own run-store namespace (D278).

A repo declares every lock it keeps, once, in its pyproject; there is no ``--lock`` flag::

    [tool.dev_lab.baselines]
    locks = [
        "tests/baselines.lock",                                         # the store's own namespace
        { lock = "migration/baselines.lock", namespace = "migration" }, # its objects under migration/
        "data/cases/**/references.lock",                                # repo-relative globs are admitted
    ]

Undeclared, a repo keeps :data:`LOCK` alone. A lock's NAMESPACE is the object prefix its rows live under in the run
store, declared beside the lock rather than derived from its path: a namespace is a store fact that outlives the
file (D44 archives the migration namespace after ``migration/`` is removed), and :data:`LOCK`'s objects already live
under the store's own prefix, which no path rule would yield without a special case.

ONE NAME GRAMMAR. A baseline is named bare in :data:`LOCK` and qualified by its lock's directory elsewhere
(``migration/torque``) -- the same spelling a rewrite quotes. :func:`resolve` maps a name to its lock; a qualifier no
declared lock answers is refused naming the declaration. :func:`lock_for_test` picks the ``baselines.lock`` whose
directory holds a row's test. A lock named ``baselines.lock`` holds baseline rows; any other declared lock holds
JSON rows carrying at least a ``name`` (and a ``sha256`` to be fetched).
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Final, cast

from dev_lab.dev.family import declared_table

__all__ = [
    'DECLARATION',
    'LOCK',
    'Lock',
    'LockRefused',
    'declared',
    'lock_for_test',
    'lock_matches',
    'named_rows',
    'qualified',
    'qualifier',
    'resolve',
]

#: The lock a repo keeps when it declares none, relative to its root; its names are bare.
LOCK: Final = PurePosixPath('tests/baselines.lock')
#: Where a repo declares its locks -- the door every refusal here names.
DECLARATION: Final = '[tool.dev_lab.baselines] locks'
_GLOB: Final = frozenset('*?[')
_ENTRY_KEYS: Final = frozenset({'lock', 'namespace'})


class LockRefused(ValueError):
    """The lock, a lookup in it, or a rewrite is refused -- the message names the row and the door."""


@dataclass(frozen=True)
class Lock:
    """A declared lock: its repo-relative path or glob, and its run-store namespace (``None``: the store's own)."""

    path: str
    namespace: str | None = None


def _entry(one: object) -> Lock:
    if isinstance(one, str) and one:
        return Lock(one)
    table = cast('dict[str, object]', one) if isinstance(one, dict) else {}
    path, namespace = table.get('lock'), table.get('namespace')
    if (
        frozenset(table) == _ENTRY_KEYS
        and isinstance(path, str)
        and path
        and isinstance(namespace, str)
        and all(namespace.split('/'))
    ):
        return Lock(path, namespace)
    msg = (
        f'{DECLARATION}: {one!r} is neither a repo-relative glob nor '
        '{ lock = "<path>", namespace = "<prefix>" } (a namespace of non-empty /-separated segments)'
    )
    raise LockRefused(msg)


def declared(root: Path) -> tuple[Lock, ...]:
    """The locks *root* declares (:data:`DECLARATION`); :data:`LOCK` alone when it declares none."""
    manifest = root / 'pyproject.toml'
    data = tomllib.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    locks: object = declared_table(data, 'baselines', {}).get('locks', [str(LOCK)])
    if not isinstance(locks, list) or not locks:
        msg = f'{DECLARATION} must be a non-empty list of locks, not {locks!r}'
        raise LockRefused(msg)
    return tuple(_entry(one) for one in cast('list[object]', locks))


def _segments_match(path: list[str], pattern: list[str]) -> bool:
    if not pattern:
        return not path
    if pattern[0] == '**':
        return any(_segments_match(path[cut:], pattern[1:]) for cut in range(len(path) + 1))
    return bool(path) and fnmatchcase(path[0], pattern[0]) and _segments_match(path[1:], pattern[1:])


def lock_matches(path: str, globs: Iterable[str]) -> bool:
    """Whether repo-relative *path* is one of the declared lock *globs* (``**`` spans any number of directories)."""
    parts = PurePosixPath(path).parts
    return any(_segments_match(list(parts), list(PurePosixPath(one).parts)) for one in globs)


def named_rows(text: str, *, where: str) -> dict[str, str]:
    """``{name: canonical row}`` of a declared lock's JSON lines; a row without a ``name`` is refused by line."""
    rows: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            name = str(payload['name'])
        except (json.JSONDecodeError, KeyError, TypeError) as why:
            msg = f'{where} line {number}: not a JSON row with a name ({why})'
            raise LockRefused(msg) from why
        rows[name] = json.dumps(payload, sort_keys=True)
    return rows


def qualifier(path: str) -> str:
    """The directory that qualifies a name in lock *path*: empty for :data:`LOCK`, whose names are bare."""
    return '' if PurePosixPath(path) == LOCK else str(PurePosixPath(path).parent)


def qualified(path: str, name: str) -> str:
    """Row *name* of lock *path* as it is named and quoted everywhere (``migration/torque``; bare in :data:`LOCK`)."""
    prefix = qualifier(path)
    return f'{prefix}/{name}' if prefix else name


def _file_of(root: Path, lock: Lock, where: str) -> str | None:
    """The lock file of *lock* in directory *where* (``''``: :data:`LOCK`'s bare names), if it serves there."""
    if not _GLOB & set(lock.path):
        return lock.path if qualifier(lock.path) == where else None
    folder = root / where
    found = sorted(
        f'{where}/{one.name}'
        for one in (folder.iterdir() if where and folder.is_dir() else ())
        if one.is_file() and lock_matches(f'{where}/{one.name}', [lock.path])
    )
    return found[0] if found else None


def resolve(root: Path, locks: Iterable[Lock], name: str) -> tuple[Lock, str, str]:
    """``(lock, lock file, row name)`` of baseline *name*; a qualifier no declared lock answers is refused."""
    locks = tuple(locks)
    where, _, row = name.rpartition('/')
    for lock in locks:
        file = _file_of(root, lock, where)
        if file is not None:
            return lock, file, row
    serves = f'lives in {where}/' if where else 'holds bare names'
    msg = (
        f'baseline {name!r}: no declared lock {serves} (declared: {[one.path for one in locks]}); '
        f'name a declared lock, or declare its lock in {DECLARATION}'
    )
    raise LockRefused(msg)


def lock_for_test(locks: Iterable[Lock], test: str) -> tuple[Lock, str]:
    """The declared ``baselines.lock`` whose directory holds *test*'s file -- the deepest one -- and its path."""
    locks = tuple(locks)
    file = PurePosixPath(test.split('::', 1)[0])
    holding = [
        lock
        for lock in locks
        if not _GLOB & set(lock.path)
        and PurePosixPath(lock.path).name == LOCK.name
        and PurePosixPath(lock.path).parent in file.parents
    ]
    if not holding:
        msg = (
            f'test {test!r} lies under no declared {LOCK.name} ({[one.path for one in locks]}); '
            f'qualify the name with a declared lock directory, or declare its lock in {DECLARATION}'
        )
        raise LockRefused(msg)
    lock = max(holding, key=lambda one: len(PurePosixPath(one.path).parts))
    return lock, lock.path

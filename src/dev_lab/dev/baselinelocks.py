"""WHICH LOCK SERVES A BASELINE -- the locks a repo declares, and the one a name or a test infers (D278, D230).

A repo declares every lock it keeps, once, in its pyproject; undeclared, it keeps :data:`LOCK` alone::

    [tool.dev_lab.baselines]
    locks = [
        "tests/baselines.lock",                                          # a path
        "data/cases/**/references.lock",                                 # a repo-relative glob
        { lock = "migration/baselines.lock", namespace = "migration" },  # a path with its declared namespace
    ]

THE LOCK OF A ROW. An explicit ``--lock`` names it and wins (:mod:`dev_lab.dev.baselines`). Without one it is
INFERRED (user ruling D230: inference is added, ``--lock`` kept): from a name qualified by a declared lock's
directory (``migration/torque``; a name in :data:`LOCK` is bare) by :func:`resolve`, else from the row's test by
:func:`lock_for_test` -- the deepest declared lock whose directory holds the test's file. A qualifier or a test no
declared lock answers is refused, naming :data:`DECLARATION`.

THE NAMESPACE IS ACCEPTED AND IS A NO-OP. The declared-locks design (pr/toolchain/baselines-declared-locks) kept
each lock's objects under its own run-store prefix. The family now keeps ONE store of lock-named objects
(:func:`dev_lab.dev.storage.lock_objects`): an object's key is its sha256 alone, a put or get is admitted by the
sha256s its lock names, the cap is measured over the one total, and the GC and archive roots are the union of
every declared lock's sha256s (:func:`dev_lab.dev.hpcaccount.archive.locked_sha256s`). The lock already scopes its
objects, so a prefix would only store identical content twice, counted twice against the cap. The declaration
shape still parses and validates, and :attr:`Lock.namespace` carries it, so a repo declaring it is not broken and
nothing it says is dropped unread.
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
    'declared_locks',
    'lock_for_test',
    'lock_matches',
    'named_rows',
    'qualified',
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
    """A declared lock: its repo-relative path or glob, and its declared namespace (accepted; a no-op, above)."""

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


def declared_locks(root: Path) -> tuple[str, ...]:
    """The lock paths and globs *root* declares, in declaration order."""
    return tuple(lock.path for lock in declared(root))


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


def qualified(path: str, name: str) -> str:
    """Row *name* of lock *path* as it is named and quoted everywhere (``migration/torque``; bare in :data:`LOCK`)."""
    return name if PurePosixPath(path) == LOCK else f'{PurePosixPath(path).parent}/{name}'


def _file_in(lock: Lock, folder: PurePosixPath) -> PurePosixPath | None:
    """The file *lock* declares in *folder* (``.``: :data:`LOCK`'s bare names), if it serves there."""
    pattern = PurePosixPath(lock.path)
    if _GLOB & set(pattern.name):
        return None
    if folder == PurePosixPath() and pattern != LOCK:
        return None
    candidate = LOCK if folder == PurePosixPath() else folder / pattern.name
    return candidate if lock_matches(str(candidate), [lock.path]) else None


def resolve(locks: Iterable[Lock], name: str) -> tuple[PurePosixPath, str]:
    """``(lock file, row name)`` of baseline *name* by its qualifier; one no declared lock answers is refused."""
    locks = tuple(locks)
    where, _, row = name.rpartition('/')
    for lock in locks:
        file = _file_in(lock, PurePosixPath(where))
        if file is not None and not (where and file == LOCK):  # LOCK's names are bare, never ``tests/<name>``
            return file, row
    serves = f'lives in {where}/' if where else 'holds bare names'
    msg = (
        f'baseline {name!r}: no declared lock {serves} (declared: {[one.path for one in locks]}); '
        f'name a declared lock with --lock, or declare its lock in {DECLARATION}'
    )
    raise LockRefused(msg)


def lock_for_test(locks: Iterable[Lock], test: str) -> PurePosixPath:
    """The declared lock whose directory holds *test*'s file -- the deepest one; none is refused naming the locks."""
    locks = tuple(locks)
    folders = PurePosixPath(test.split('::', 1)[0]).parents
    holding = [
        file
        for lock in locks
        for folder in folders
        if folder != PurePosixPath() and (file := _file_in(lock, folder)) is not None
    ]
    if not holding:
        msg = (
            f'test {test!r} lies under no declared lock ({[one.path for one in locks]}); name its lock with --lock, '
            f'qualify the name with a declared lock directory, or declare its lock in {DECLARATION}'
        )
        raise LockRefused(msg)
    return max(holding, key=lambda one: len(one.parts))

"""BASELINES LIVE IN THE OBJECT STORE -- a repo keeps the LOCKS, never the data a test compares against.

User ruling 2026-11-24 (H2). Every recorded data file a test compares against (a golden, a reference curve, a
vendor export) lives in the family's ONE store of lock-named objects (:func:`dev_lab.dev.storage.lock_objects`,
``[storage] objects`` capped by ``objects_cap``). The repo keeps its locks -- :data:`LOCK`
(``tests/baselines.lock``) by default, or any lock it declares (``references.lock`` of a case, below): one JSON
row per baseline -- ``test`` (the test id comparing against it), ``sha256``
(its content hash), ``name``, ``command`` (what produced it) and ``source_sha`` (the commit it was produced at).
A test reads a baseline through the local cache, ``output/cache/<store>/baselines/<sha256>``, re-hashed on
every read: a cache entry that no longer hashes is refetched, never served.

THE DOOR, generic for any family repo::

    python -m dev_lab.dev.baselines get <name> [<name> ...] [--lock L]   # fetch into the cache, print each path
    python -m dev_lab.dev.baselines put <file> --name N --test T --command "<cmd>" --kind K [--lock L] [--source-sha S]
    python -m dev_lab.dev.baselines verify [--commit <sha>]

THE LOCK IS NAMED OR INFERRED (D230). ``--lock`` is the repo-relative lock file the row lives in and wins; it must
be one the repo declares (:func:`~dev_lab.dev.baselinelocks.declared_locks`), so a consumer publishes data rows
under its own ``data/cases/<case>/references.lock``. Without it the lock is inferred
(:mod:`dev_lab.dev.baselinelocks`): from a name qualified by a declared lock's directory (``get
data/cases/ipm/torque``; a name in :data:`LOCK` is bare), else, for ``put``, from the declared lock whose directory
holds ``--test``'s file; an undeclared qualifier or test is refused naming the declaration. ``put`` writes the row
and uploads in ONE step through the one upload door (:mod:`dev_lab.dev._baselines_store`): only the sha256s THAT
lock names are admitted, ``--kind`` is the object's class (``reference`` or ``raw-input``; anything regenerable is
refused, ``ORACLE-SCOPE``), and an upload that would cross the family's cap is refused naming its size, the measured
total and the cap (``ORACLE-CAPACITY``); a refused upload leaves the lock as it was. ``get`` reads only the rows of
the lock it names.

``verify`` refuses (1) a malformed declared ``baselines.lock``, (2) in a PRIVATE repo, a tracked DATA file under
``tests/`` (code and in-code expected values only, :func:`data_files`) -- a public repo keeps its synthetic fixtures
in git, each scanned for private markers (:mod:`dev_lab.dev._baselines_scope`, ruling 2026-11-30), and with
``--commit`` (3) a commit that REWRITES a baseline -- a row of a declared lock whose content moved -- without
quoting old and new numbers in its message, one line per rewritten name::

    baseline <name>: old <number> new <number>

(:func:`unquoted`; a golden may only agree better, and an unquoted rewrite is an unchecked claim). An added row is
no rewrite. Each refusal names its cause and this door.

EVERY DECLARED LOCK (FAM-02). The rewrite rule reaches any lock a repo declares in ``[tool.dev_lab.baselines]
locks`` (:mod:`dev_lab.dev.baselinelocks`), not only :data:`LOCK`. A declared lock is JSON lines with a ``name`` per
row; a row whose content moved is a rewrite. A name in a lock other than :data:`LOCK` is quoted qualified by its
lock's directory (``baseline data/cases/ipm/torque: ...``), so two case locks that both hold ``torque`` are quoted
apart.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit
from lab_commons.objects import STORE_ORDER, ObjectRefused

from dev_lab.dev._baselines_scope import data_refusals
from dev_lab.dev._baselines_store import Store, Undeclared, object_store
from dev_lab.dev.baselinelocks import (
    LOCK,
    LockRefused,
    declared,
    declared_locks,
    lock_for_test,
    lock_matches,
    named_rows,
    qualified,
    resolve,
)
from dev_lab.dev.privatemarkers import repo_is_private
from dev_lab.dev.reports import StepReport

__all__ = [
    'CACHE',
    'CODE_NAMES',
    'CODE_SUFFIXES',
    'DOOR',
    'RULE',
    'Row',
    'Store',
    'Visibility',
    'admitted',
    'chosen',
    'data_files',
    'get',
    'main',
    'parse_lock',
    'put',
    'read_lock',
    'refusals',
    'rewrites',
    'rewritten',
    'staged_rewrites',
    'step',
    'unquoted',
    'write_lock',
]

#: The local cache root, relative to the repo root; ``<store>/baselines/<sha256>`` beneath it.
CACHE: Final = PurePosixPath('output/cache')
DOOR: Final = 'python -m dev_lab.dev.baselines'
#: What may be tracked under ``tests/``: code, and the files a Rust test crate cannot exist without.
CODE_SUFFIXES: Final = frozenset({'.py', '.pyi', '.rs', '.js', '.mjs', '.cjs', '.ts', '.tsx'})
CODE_NAMES: Final = frozenset({'Cargo.toml', 'Cargo.lock', LOCK.name})
#: How a repo's visibility is read: ``(private, why unread)`` (:func:`~dev_lab.dev.privatemarkers.repo_is_private`).
type Visibility = Callable[[Path], tuple[bool, str]]
_GIT: Final = shutil.which('git') or 'git'
_SHA256: Final = re.compile(r'^[0-9a-f]{64}$')
_NUMBER: Final = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'


@dataclass(frozen=True)
class Row:
    """One baseline: the test comparing against it, its hash, its name, and how and where it was produced."""

    test: str
    sha256: str
    name: str
    command: str
    source_sha: str


def read_lock(lock: Path) -> list[Row]:
    """The rows of *lock*, sorted by name; absent is none; a malformed row is refused by its line."""
    return parse_lock(lock.read_text(encoding='utf-8'), where=str(lock)) if lock.is_file() else []


def parse_lock(text: str, *, where: str) -> list[Row]:
    """The rows lock *text* (read from *where*) holds, sorted by name; a malformed row is refused by its line."""
    lock = where
    rows: dict[str, Row] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            row = Row(**{key: str(payload[key]) for key in Row.__dataclass_fields__})
        except (json.JSONDecodeError, KeyError, TypeError) as why:
            fields = list(Row.__dataclass_fields__)
            msg = f'{lock} line {number}: not a baseline row {fields} ({why}); write it with {DOOR} put'
            raise LockRefused(msg) from why
        if not _SHA256.match(row.sha256):
            msg = f'{lock} line {number}: sha256 {row.sha256!r} is not a sha256 hex digest; write it with {DOOR} put'
            raise LockRefused(msg)
        if row.name in rows:
            msg = f'{lock} line {number}: baseline {row.name!r} is locked twice'
            raise LockRefused(msg)
        rows[row.name] = row
    return [rows[name] for name in sorted(rows)]


def write_lock(lock: Path, rows: Iterable[Row]) -> None:
    """Write *rows* to *lock*, one sorted JSON row per line, so a rewrite is a one-line diff."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=lambda row: row.name)
    lock.write_text(
        ''.join(json.dumps(asdict(row), sort_keys=True) + '\n' for row in ordered), encoding='utf-8', newline='\n'
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def admitted(root: Path, lock: PurePosixPath) -> Path:
    """The file of *lock* (repo-relative) when *root* declares it (:func:`declared_locks`); else refused by name."""
    globs = declared_locks(root)
    if lock.is_absolute() or '..' in lock.parts or not lock_matches(str(lock), globs):
        msg = (
            f'{lock} is not a lock this repo declares ({", ".join(globs)}): name a repo-relative lock it declares, '
            'or declare it in pyproject.toml [tool.dev_lab.baselines] locks'
        )
        raise LockRefused(msg)
    return root / lock


def chosen(root: Path, name: str, *, lock: PurePosixPath | None = None, test: str = '') -> tuple[PurePosixPath, str]:
    """``(lock, row name)`` of *name*: the explicit *lock* wins; else inferred by a qualified name, then by *test*.

    Inference (:mod:`dev_lab.dev.baselinelocks`) is tried only without *lock*; with no *test* (``get``) a bare name
    is :data:`LOCK`'s.
    """
    if lock is not None:
        return lock, name
    locks = declared(root)
    if '/' in name or not test:
        return resolve(locks, name)
    return lock_for_test(locks, test), name


def put(
    root: Path, source: Path, *, name: str, test: str, command: str, source_sha: str, kind: str, store: Store,
    lock: PurePosixPath | None = None,
) -> Row:  # fmt: skip
    """Lock *source* as *name* in its declared lock (replacing that name's row) and upload it as *kind*, in one step.

    The lock is *lock* when given, else :func:`chosen` infers it. The row is written FIRST, so the door admits the
    object as named by the lock; a refused upload restores the lock.
    """
    lock, name = chosen(root, name, lock=lock, test=test)
    path = admitted(root, lock)
    before = read_lock(path)
    row = Row(test=test, sha256=_sha256(source), name=name, command=command, source_sha=source_sha)
    rows = [*(one for one in before if one.name != name), row]
    path.parent.mkdir(parents=True, exist_ok=True)
    write_lock(path, rows)
    try:
        store.put(source, lock={one.sha256 for one in rows}, kind=kind)
    except BaseException:
        if before:
            write_lock(path, before)
        else:
            path.unlink()
        raise
    return row


def get(root: Path, name: str, *, store: Store, lock: PurePosixPath | None = None) -> Path:
    """The cached path of baseline *name* of *lock* (else :func:`chosen`), fetched on a miss or a mis-hash."""
    return _fetch(root, *chosen(root, name, lock=lock), store=store)


def _fetch(root: Path, lock: PurePosixPath, name: str, *, store: Store) -> Path:
    """The cached path of row *name* of the chosen *lock*, fetched when the cache lacks it or no longer hashes."""
    path = root / lock
    rows = {row.name: row for row in read_lock(path)}
    if name not in rows:
        msg = f'baseline {name!r} is not in {lock} ({sorted(rows)}); add it with {DOOR} put --lock {lock}'
        raise LockRefused(msg)
    row = rows[name]
    cached = root / CACHE / store.name / 'baselines' / row.sha256
    if cached.is_file() and _sha256(cached) == row.sha256:
        return cached
    store.get(row.sha256, cached, lock={one.sha256 for one in rows.values()})
    if _sha256(cached) != row.sha256:
        cached.unlink()
        msg = f'baseline {name!r}: the store returned bytes that do not hash to {row.sha256[:16]}; discarded'
        raise LockRefused(msg)
    return cached


def rewritten(old: Iterable[Row], new: Iterable[Row]) -> tuple[str, ...]:
    """The names locked in both *old* and *new* whose hash moved -- a rewrite; an added row is none."""
    before = {row.name: row.sha256 for row in old}
    return tuple(sorted(row.name for row in new if row.name in before and before[row.name] != row.sha256))


def unquoted(names: Iterable[str], message: str) -> tuple[str, ...]:
    """The rewritten *names* whose ``baseline <name>: old <number> new <number>`` line *message* lacks."""
    return tuple(
        name
        for name in names
        if not re.search(rf'^baseline {re.escape(name)}: old {_NUMBER}\S* new {_NUMBER}', message, re.MULTILINE)
    )


def data_files(tracked: Iterable[str]) -> list[str]:
    """The tracked paths under ``tests/`` that are data, not code (:data:`CODE_SUFFIXES`, :data:`CODE_NAMES`)."""
    found: list[str] = []
    for path in tracked:
        pure = PurePosixPath(path)
        if pure.parts[:1] == ('tests',) and pure.suffix not in CODE_SUFFIXES and pure.name not in CODE_NAMES:
            found.append(path)
    return sorted(found)


def _git(root: Path, *args: str) -> str:
    return _door.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=True, timeout=120
    ).stdout


def _lock_files(root: Path) -> list[str]:
    """Every declared lock of *root* that exists: tracked ones matching a declared glob, and declared paths."""
    globs = declared_locks(root)
    tracked = [one for one in _git(root, 'ls-files', '-z').split('\0') if one and lock_matches(one, globs)]
    return sorted({*tracked, *(one for one in globs if (root / one).is_file())})


def _say(line: str) -> None:
    emit(line, err=True)


def refusals(root: Path, commit: str | None = None, *, visibility: Visibility = repo_is_private) -> list[str]:
    """Every refusal ``verify`` names for *root* (and *commit*'s rewrites): malformed lock, tracked test data.

    Tracked test data is refused only in a private repo (:mod:`dev_lab.dev._baselines_scope`, ruling 2026-11-30).
    """
    refusals: list[str] = []
    for path in (one for one in _lock_files(root) if PurePosixPath(one).name == LOCK.name):
        try:
            parse_lock((root / path).read_text(encoding='utf-8'), where=path)
        except LockRefused as why:
            refusals.append(str(why))
    tracked = _git(root, 'ls-files', '--', 'tests').splitlines()
    refusals += data_refusals(root, data_files(tracked), DOOR, visibility=visibility, say=_say)
    if commit:
        changed = _git(root, 'diff-tree', '--no-commit-id', '-r', '--name-only', '--diff-filter=M', '-z', commit)
        names = rewrites(root, f'{commit}^', commit, changed.split('\0'))
        message = _git(root, 'log', '-1', '--format=%B', commit)
        refusals += [
            f'{commit[:12]} rewrites baseline {name!r} without quoting its numbers: add the line '
            f'"baseline {name}: old <number> new <number>" to the commit message'
            for name in unquoted(names, message)
        ]
    return refusals


#: The rule a staged rewrite without its numbers breaks; its refusal leads with it (docs-src/dev/refusals.md).
RULE: Final = 'BASELINE-REWRITE-QUOTED'


def _lock_text(root: Path, rev: str, path: str) -> str:
    try:
        return _git(root, 'show', f'{rev}:{path}')
    except subprocess.CalledProcessError:
        return ''


def rewrites(root: Path, before: str, after: str, paths: Iterable[str]) -> tuple[str, ...]:
    """The qualified names of every row a declared lock among *paths* rewrites from *before* to *after*, sorted.

    A rev of ``''`` is the index.
    """
    globs = declared_locks(root)
    names: list[str] = []
    for path in (one for one in paths if one and lock_matches(one, globs)):
        old = named_rows(_lock_text(root, before, path), where=f'{before}:{path}')
        new = named_rows(_lock_text(root, after, path), where=f'{after}:{path}')
        names += [qualified(path, name) for name, row in new.items() if name in old and old[name] != row]
    return tuple(sorted(names))


def staged_rewrites(root: Path) -> tuple[str, ...]:
    """The qualified names of every row a STAGED declared lock rewrites against ``HEAD``, sorted."""
    staged = _git(root, 'diff', '--cached', '--name-only', '--diff-filter=M', '-z').split('\0')
    return rewrites(root, 'HEAD', '', staged)


def _check_message(root: Path, message: str) -> int:
    """The commit-msg row: every STAGED declared lock against HEAD's, judged before the commit exists."""
    missing = unquoted(staged_rewrites(root), message)
    for name in missing:
        emit(
            f'{RULE}: this commit rewrites baseline {name!r} without quoting its numbers.\n'
            f'add the line "baseline {name}: old <number> new <number>" to the message and commit again\n'
            f'details: docs-src/dev/refusals.md#{RULE.lower()} (dev-lab)',
            err=True,
        )
    return 1 if missing else 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.baselines {get,put,verify}``; exit 0 done, 1 refused."""
    parser = argparse.ArgumentParser(
        prog=DOOR, description='Baselines in the object store, declared locks in the repo.'
    )
    sub = parser.add_subparsers(dest='verb', required=True)
    fetch = sub.add_parser('get', help='fetch baselines into the local cache and print each path')
    fetch.add_argument('names', nargs='+', help=f'bare in {LOCK}, else qualified: <declared lock dir>/<name>')
    fetch.add_argument(
        '--lock', type=PurePosixPath, default=None, help='the declared lock naming them (default: inferred by name)'
    )
    store = sub.add_parser('put', help='store a file and lock it')
    store.add_argument('file', type=Path)
    store.add_argument('--name', required=True, help='bare, or <declared lock dir>/<name> to infer its lock')
    store.add_argument('--test', required=True, help='the test id comparing against it')
    store.add_argument('--command', required=True, help='the command that produced it')
    store.add_argument('--source-sha', default='', help='the commit it was produced at (default: HEAD)')
    store.add_argument('--kind', required=True, choices=STORE_ORDER, help='the object class it is stored as')
    store.add_argument(
        '--lock',
        type=PurePosixPath,
        default=None,
        help='the declared lock it goes in (default: inferred by a qualified --name, else by --test)',
    )
    hook = sub.add_parser('check-message', help='commit-msg row: refuse an unquoted staged rewrite')
    hook.add_argument('message_file', type=Path)
    check = sub.add_parser('verify', help='refuse a malformed lock, tracked test data, an unquoted rewrite')
    check.add_argument('--commit', default=None, help='also judge this commit`s lock rewrites against its message')
    parsed = parser.parse_args(argv)
    root = Path.cwd()
    try:
        if parsed.verb == 'get':
            target = object_store(root)
            for name in parsed.names:
                emit(str(get(root, name, lock=parsed.lock, store=target)))
        elif parsed.verb == 'put':
            sha = parsed.source_sha or _git(root, 'rev-parse', 'HEAD').strip()
            lock, name = chosen(root, parsed.name, lock=parsed.lock, test=parsed.test)
            row = put(
                root, parsed.file, lock=lock, name=name, test=parsed.test, command=parsed.command, source_sha=sha,
                kind=parsed.kind, store=object_store(root),
            )  # fmt: skip
            emit(f'locked {row.name} = {row.sha256} in {lock}')
        elif parsed.verb == 'check-message':
            return _check_message(root, parsed.message_file.read_text(encoding='utf-8'))
        else:
            refusals = globals()['refusals'](root, parsed.commit)
            for line in refusals:
                emit(f'baselines: refused -- {line}', err=True)
            return 1 if refusals else 0
    except (LockRefused, ObjectRefused, Undeclared) as why:
        emit(f'baselines: refused -- {why}', err=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())


def step(root: Path, *, visibility: Visibility = repo_is_private) -> StepReport:
    """``baselines verify`` as a verify step of its own: red by name on any refusal (:func:`refusals`)."""
    name = 'baselines verify'
    try:
        found = refusals(root, visibility=visibility)
    except (OSError, subprocess.CalledProcessError) as cannot:
        return StepReport(name=name, truncated=(f'{name}: cannot read the checkout: {cannot}',))
    except LockRefused as refused:
        emit(f'baselines: refused -- {refused}', err=True)
        return StepReport(name=name, reported=(name,), failures=(name,))
    for line in found:
        emit(f'baselines: refused -- {line}', err=True)
    return StepReport(name=name, reported=(name,), failures=(name,) if found else ())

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

THE DOOR NAMES ITS LOCK. ``--lock`` is the repo-relative lock file the row lives in (default :data:`LOCK`); it must
be one the repo declares (:func:`declared_locks`), so a consumer publishes data rows under its own
``data/cases/<case>/references.lock``. ``put`` writes the row and uploads in ONE step through the one upload door
(:mod:`dev_lab.dev._baselines_store`): only the sha256s THAT lock names are admitted, ``--kind`` is the object's
class (``reference`` or ``raw-input``; anything regenerable is refused, ``ORACLE-SCOPE``), and an upload that would
cross the family's cap is refused naming its size, the measured total and the cap (``ORACLE-CAPACITY``); a refused
upload leaves the lock as it was. ``get`` reads only the rows of the lock it names.

``verify`` refuses (1) a malformed lock, (2) in a PRIVATE repo, a tracked DATA file under ``tests/`` (code and
in-code expected values only, :func:`data_files`) -- a public repo keeps its synthetic fixtures in git, each scanned
for private markers (:mod:`dev_lab.dev._baselines_scope`, ruling 2026-11-30), and with ``--commit`` (3) a
commit that REWRITES a baseline -- a lock row whose hash moved -- without quoting old and new numbers in its message,
one line per rewritten name::

    baseline <name>: old <number> new <number>

(:func:`unquoted`; a golden may only agree better, and an unquoted rewrite is an unchecked claim). An added row
is no rewrite. Each refusal names its cause and this door.

EVERY DECLARED LOCK (FAM-02). The rewrite rule reaches any lock a repo declares, not only :data:`LOCK`::

    [tool.dev_lab.baselines]
    locks = ["tests/baselines.lock", "data/cases/**/references.lock"]   # repo-relative globs; default [LOCK]

A declared lock is JSON lines with a ``name`` per row; a row whose content moved is a rewrite. A name in a lock
other than :data:`LOCK` is quoted qualified by its lock's directory (``baseline data/cases/ipm/torque: ...``), so
two case locks that both hold ``torque`` are quoted apart.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit
from lab_commons.objects import STORE_ORDER, ObjectRefused

from dev_lab.dev._baselines_scope import data_refusals
from dev_lab.dev._baselines_store import Store, Undeclared, object_store
from dev_lab.dev.family import declared_table
from dev_lab.dev.privatemarkers import repo_is_private
from dev_lab.dev.reports import StepReport

__all__ = [
    'CACHE',
    'CODE_NAMES',
    'CODE_SUFFIXES',
    'DOOR',
    'LOCK',
    'RULE',
    'LockRefused',
    'Row',
    'Store',
    'Visibility',
    'admitted',
    'data_files',
    'declared_locks',
    'get',
    'lock_matches',
    'main',
    'parse_lock',
    'put',
    'read_lock',
    'refusals',
    'rewritten',
    'staged_rewrites',
    'step',
    'unquoted',
    'write_lock',
]

#: The default lock, relative to the repo root; any lock the repo declares may be named instead.
LOCK: Final = PurePosixPath('tests/baselines.lock')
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


class LockRefused(ValueError):
    """The lock, a lookup in it, or a rewrite is refused -- the message names the row and the door."""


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


def put(
    root: Path, source: Path, *, lock: PurePosixPath, name: str, test: str, command: str, source_sha: str, kind: str,
    store: Store,
) -> Row:  # fmt: skip
    """Lock *source* as *name* in the declared *lock* (replacing that name's row) and upload it as *kind*, in one step.

    The row is written FIRST, so the door admits the object as named by *lock*; a refused upload restores the lock.
    """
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


def get(root: Path, name: str, *, lock: PurePosixPath, store: Store) -> Path:
    """The cached path of baseline *name* of *lock*, fetched when the cache lacks it or no longer hashes."""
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


def _rows_at(root: Path, rev: str) -> list[Row]:
    try:
        text = _git(root, 'show', f'{rev}:{LOCK}')
    except subprocess.CalledProcessError:
        return []
    return parse_lock(text, where=f'{rev}:{LOCK}')


def _say(line: str) -> None:
    emit(line, err=True)


def refusals(root: Path, commit: str | None = None, *, visibility: Visibility = repo_is_private) -> list[str]:
    """Every refusal ``verify`` names for *root* (and *commit*'s rewrites): malformed lock, tracked test data.

    Tracked test data is refused only in a private repo (:mod:`dev_lab.dev._baselines_scope`, ruling 2026-11-30).
    """
    refusals: list[str] = []
    try:
        read_lock(root / LOCK)
    except LockRefused as why:
        refusals.append(str(why))
    tracked = _git(root, 'ls-files', '--', 'tests').splitlines()
    refusals += data_refusals(root, data_files(tracked), DOOR, visibility=visibility, say=_say)
    if commit:
        names = rewritten(_rows_at(root, f'{commit}^'), _rows_at(root, commit))
        message = _git(root, 'log', '-1', '--format=%B', commit)
        refusals += [
            f'{commit[:12]} rewrites baseline {name!r} without quoting its numbers: add the line '
            f'"baseline {name}: old <number> new <number>" to the commit message'
            for name in unquoted(names, message)
        ]
    return refusals


#: The rule a staged rewrite without its numbers breaks; its refusal leads with it (docs-src/dev/refusals.md).
RULE: Final = 'BASELINE-REWRITE-QUOTED'


def declared_locks(root: Path) -> tuple[str, ...]:
    """The lock globs *root* declares (``[tool.dev_lab.baselines] locks``); :data:`LOCK` when it declares none."""
    manifest = root / 'pyproject.toml'
    data = tomllib.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    locks: object = declared_table(data, 'baselines', {}).get('locks', [str(LOCK)])
    entries = cast('list[object]', locks) if isinstance(locks, list) else []
    globs = tuple(one for one in entries if isinstance(one, str) and one)
    if not globs or len(globs) != len(entries):
        msg = f'[tool.dev_lab.baselines] locks must be a list of repo-relative globs, not {locks!r}'
        raise LockRefused(msg)
    return globs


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


def _named_rows(text: str, *, where: str) -> dict[str, str]:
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


def _lock_text(root: Path, rev: str, path: str) -> str:
    try:
        return _git(root, 'show', f'{rev}:{path}')
    except subprocess.CalledProcessError:
        return ''


def staged_rewrites(root: Path) -> tuple[str, ...]:
    """The quoted names of every row a STAGED declared lock rewrites against ``HEAD``, sorted."""
    globs = declared_locks(root)
    staged = _git(root, 'diff', '--cached', '--name-only', '--diff-filter=M', '-z').split('\0')
    names: list[str] = []
    for path in (one for one in staged if one and lock_matches(one, globs)):
        old = _named_rows(_lock_text(root, 'HEAD', path), where=f'HEAD:{path}')
        new = _named_rows(_lock_text(root, '', path), where=f':{path}')
        prefix = '' if path == str(LOCK) else f'{PurePosixPath(path).parent}/'
        names += [f'{prefix}{name}' for name, row in new.items() if name in old and old[name] != row]
    return tuple(sorted(names))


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
    parser = argparse.ArgumentParser(prog=DOOR, description='Baselines in the run store, one lock in the repo.')
    sub = parser.add_subparsers(dest='verb', required=True)
    fetch = sub.add_parser('get', help='fetch baselines into the local cache and print each path')
    fetch.add_argument('names', nargs='+')
    fetch.add_argument('--lock', type=PurePosixPath, default=LOCK, help=f'the lock naming them (default {LOCK})')
    store = sub.add_parser('put', help='store a file and lock it')
    store.add_argument('file', type=Path)
    store.add_argument('--name', required=True)
    store.add_argument('--test', required=True, help='the test id comparing against it')
    store.add_argument('--command', required=True, help='the command that produced it')
    store.add_argument('--source-sha', default='', help='the commit it was produced at (default: HEAD)')
    store.add_argument('--kind', required=True, choices=STORE_ORDER, help='the object class it is stored as')
    store.add_argument(
        '--lock', type=PurePosixPath, default=LOCK, help=f'the declared lock it goes in (default {LOCK})'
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
            row = put(
                root, parsed.file, lock=parsed.lock, name=parsed.name, test=parsed.test, command=parsed.command,
                source_sha=sha, kind=parsed.kind, store=object_store(root),
            )  # fmt: skip
            emit(f'locked {row.name} = {row.sha256} in {parsed.lock}')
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
    for line in found:
        emit(f'baselines: refused -- {line}', err=True)
    return StepReport(name=name, reported=(name,), failures=(name,) if found else ())

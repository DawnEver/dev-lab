"""``python -m dev_lab.dev.oraclegc report`` -- which objects of the family's object store no lock names (ruling D86).

The object store (``[storage] objects``, :func:`dev_lab.dev.storage.lock_objects`) is content-addressed and
write-once: an object lives under ``sha256/<sha>`` (:data:`lab_commons.objects.OBJECTS_PREFIX`), and a repo names
the objects it needs by sha256 in a committed lock file (:data:`LOCK_NAMES`). The GC ROOTS are every lock on EVERY
branch of EVERY family repo (``[repos]`` of the machine file): a branch nobody has merged yet still needs its objects.

This lane is REPORT-ONLY: there is no delete verb. ``report`` writes, under
``<output>/<yy>/<mm>/<dd>/oraclegc/``, the objects no root names (size and age), the sha256s a lock names that the
store does not hold, and totals. A later ``--apply`` is a separate user ruling.

WHICH FILES NAME ROOTS. ALWAYS every tracked ``*.lock`` whose rows name an object by a bare sha256 (discovered by
content: a package manager's ``sha256:<hex>`` digests do not count), plus :data:`LOCK_NAMES`, any ``--lock`` name and
the repo's declared ``locks`` -- each source only ADDS to the root set, so a forgotten declaration can only keep more.
The report names every file it rooted. A repo whose objects are named by a field
in other tracked files declares them in its own pyproject, read at EACH branch tip (:data:`OWN_TABLE`, e.g.
``roots = [{ glob = "cases/**/*.toml", key = "sha256" }]``). A repo that cannot declare (a frozen pre-v1
repo whose goldens and material cards carry ``sha256 = "..."`` until v1's migration re-homes them under D86) is
declared for it in :data:`FAMILY_TABLE` of the FAMILY file (the config source's ``family.toml``), which every machine
file layers under it (:func:`lab_commons.config.section`); ``configcheck`` checks it there and refuses it in a host
file. Not a host file or a local table: a root set that differs per machine would make one box's garbage another
box's live object. Not dev-lab's pyproject: a member's name is a
private fact a tracked public file does not hold. A malformed pattern is :class:`PatternRefused`.

``--apply`` (deleting what the report lists) does not delete and is not to be made to on this module's say: it is
gated on the user's ruling after the D86 re-homing. Its first gate is :func:`undeclared_locks`: a repo that does not
declare its lock list explicitly (:data:`LOCKS_KEY`) refuses any delete, naming the key and the door.

A PARTIAL ROOT SET IS REFUSED, never reported: a repo whose branches cannot be listed, or whose branch tip is not in
the local checkout, would make every object only it names look like garbage. :class:`RootsUnread` names each such
repo and its remedy, and no report is written.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any, Final, Protocol, cast

from lab_commons import launch as _door
from lab_commons.config import section
from lab_commons.home import repos
from lab_commons.log import emit
from lab_commons.objects import OBJECTS_PREFIX

from dev_lab.dev.artifactstores import RcloneStore
from dev_lab.dev.datedlog import dated_log, declared_output
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.storage import lock_objects

__all__ = [
    'FAMILY_TABLE',
    'LOCK_NAMES',
    'OWN_TABLE',
    'Forge',
    'GitForge',
    'LocksUndeclared',
    'Missing',
    'Pattern',
    'PatternRefused',
    'Report',
    'RootsUnread',
    'Store',
    'Stored',
    'Unreferenced',
    'collect_roots',
    'family_patterns',
    'main',
    'patterns_of',
    'render',
    'report',
    'undeclared_locks',
]

#: The basenames of the files that name stored objects by sha256, at any depth of a tree (the object door's locks).
LOCK_NAMES: Final = ('references.lock', 'baselines.lock')
#: The report's kind: its leaf directory under the dated output tree.
KIND: Final = 'oraclegc'

#: A stored object's key: ``sha256/<sha>``, two segments.
_KEY_SEGMENTS: Final = 2
_SHA256: Final = re.compile(r'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])')
_HEAD: Final = re.compile(r'^([0-9a-f]{40})\trefs/heads/(\S+)$', re.MULTILINE)
_GIT: Final = 'git'
_KEY: Final = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')
#: Where a repo declares its own root patterns, in its pyproject at each branch tip.
OWN_TABLE: Final = '[tool.dev_lab.oraclegc] roots'
#: Where the family declares them for a repo that cannot (a frozen one): the family file, rendered into every
#: machine file.
FAMILY_TABLE: Final = '[oraclegc.repos]'
#: Where a repo declares its lock list explicitly (repo-relative globs); a delete refuses without it.
LOCKS_KEY: Final = '[tool.dev_lab.oraclegc] locks'
#: A package manager's digest (``sha256:<hex>``, e.g. uv.lock): not a run-store object name.
_DIGEST: Final = re.compile(r'sha256:[0-9a-f]{64}')


class RootsUnread(RuntimeError):
    """One or more repos could not be read; the root set would be partial, so no report is written."""


class LocksUndeclared(RuntimeError):
    """A delete was asked of a repo that does not declare its lock list explicitly."""


class PatternRefused(RootsUnread):
    """A declared root pattern is malformed: the repo's roots cannot be read as declared."""


@dataclass(frozen=True)
class Pattern:
    """Tracked files matching *glob* name roots by the value of their field *key* (``key = "<sha256>"``)."""

    glob: str
    key: str

    def matches(self, path: str) -> bool:
        """Whether the tracked POSIX *path* matches; a leading ``**/`` matches the top level too."""
        return fnmatchcase(path, self.glob) or (self.glob.startswith('**/') and fnmatchcase(path, self.glob[3:]))


def _keyed(key: str) -> re.Pattern[str]:
    """``key = "<sha256>"`` (TOML, inline tables too) or ``"key": "<sha256>"`` (JSON): the sha256."""
    return re.compile(rf'(?<![\w-])["\']?{re.escape(key)}["\']?\s*[=:]\s*["\']([0-9a-f]{{64}})["\']')


class Forge(Protocol):
    """Where a repo's branches are read: branch name -> tip sha, every branch the forge holds."""

    def heads(self, name: str, checkout: Path) -> Mapping[str, str]:
        """Every branch of *name* on its forge; raises :class:`RootsUnread` when it cannot be listed."""
        ...


class Store(Protocol):
    """The object store's listing: ``rclone lsjson -R`` rows (``Path``, ``Size``, ``ModTime``), every key."""

    def files(self) -> list[dict[str, Any]]:
        """Every file the store holds, paths relative to its root."""
        ...


@dataclass(frozen=True)
class GitForge:
    """The forge as ``git ls-remote --heads origin``, through the network-verb door."""

    run: Callable[..., Any] | None = None

    def heads(self, name: str, checkout: Path) -> Mapping[str, str]:
        """The heads ``origin`` advertises; a refusal or an empty answer is :class:`RootsUnread`."""
        argv = [_GIT, '-C', str(checkout), 'ls-remote', '--heads', 'origin']
        done = run_network_verb(argv) if self.run is None else run_network_verb(argv, run=self.run)
        found = {branch: sha for sha, branch in _HEAD.findall(done.attempts[-1].output if done.attempts else '')}
        if not done.ok or not found:
            msg = f'{name}: the forge listed no branches ({done.remedy})'
            raise RootsUnread(msg)
        return found


@dataclass(frozen=True)
class Stored:
    """One object the store holds."""

    sha256: str
    bytes: int
    modified: datetime


@dataclass(frozen=True)
class Unreferenced:
    """An object no lock names, with its age at the report's instant."""

    stored: Stored
    age_days: float


@dataclass(frozen=True)
class Missing:
    """A sha256 a lock names that the store does not hold, with every place naming it."""

    sha256: str
    named_by: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    """What the store holds against what the family names."""

    repos: tuple[str, ...]
    branches: int
    stored: tuple[Stored, ...]
    referenced: int
    unreferenced: tuple[Unreferenced, ...]
    missing: tuple[Missing, ...]
    foreign: tuple[str, ...] = field(default=())
    rooted: tuple[str, ...] = field(default=())


def _git(checkout: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run(
        [_GIT, '-C', str(checkout), *args], capture_output=True, text=True, encoding='utf-8', errors='replace',
        check=False,
    )  # fmt: skip


def _pattern(entry: object, where: str) -> Pattern:
    held = cast('dict[str, object]', entry) if isinstance(entry, dict) else None
    if held is None or set(held) != {'glob', 'key'}:
        msg = f'{where}: each root is {{ glob = "<tracked-file glob>", key = "<field>" }}, got {entry!r}'
        raise PatternRefused(msg)
    glob, key = held['glob'], held['key']
    if not isinstance(glob, str) or not glob or '\\' in glob or glob.startswith('/') or '..' in glob.split('/'):
        msg = f'{where}: glob {glob!r} must be a relative POSIX glob inside the tree'
        raise PatternRefused(msg)
    if not isinstance(key, str) or _KEY.fullmatch(key) is None:
        msg = f'{where}: key {key!r} must be one bare field name'
        raise PatternRefused(msg)
    return Pattern(glob, key)


def patterns_of(table: object, where: str) -> tuple[Pattern, ...]:
    """The ``roots`` list of an ``oraclegc`` table, validated; a malformed one is :class:`PatternRefused`."""
    if table is None:
        return ()
    held = cast('dict[str, object]', table) if isinstance(table, dict) else None
    roots = None if held is None else held.get('roots', [])
    locks = None if held is None else held.get('locks', [])
    bad_locks = not isinstance(locks, list) or not all(isinstance(g, str) and g for g in cast('list[object]', locks))
    if held is None or set(held) - {'roots', 'locks'} or not isinstance(roots, list) or bad_locks:
        msg = (
            f'{where}: the table holds only roots = [{{ glob = ..., key = ... }}, ...] '
            f'and locks = ["<glob>", ...], got {table!r}'
        )
        raise PatternRefused(msg)
    return tuple(_pattern(entry, where) for entry in cast('list[object]', roots))


def declared_locks(table: object) -> tuple[str, ...] | None:
    """The ``locks`` globs of a repo's own ``oraclegc`` table, or None when it declares none."""
    held = cast('dict[str, object]', table) if isinstance(table, dict) else {}
    locks = held.get('locks')
    return tuple(cast('list[str]', locks)) if isinstance(locks, list) else None


def undeclared_locks(repos: Mapping[str, Path]) -> list[str]:
    """Each repo whose checked-out pyproject declares no explicit lock list (:data:`LOCKS_KEY`), with its door."""
    refused: list[str] = []
    for name, checkout in sorted(repos.items()):
        shown = _git(checkout, 'show', 'HEAD:pyproject.toml')
        parsed: dict[str, Any] = tomllib.loads(shown.stdout) if shown.returncode == 0 else {}
        own = cast('dict[str, Any]', cast('dict[str, Any]', parsed.get('tool', {})).get('dev_lab', {}))
        if declared_locks(own.get('oraclegc')) is None:
            refused.append(
                f'{name}: declares no {LOCKS_KEY} -- declare it in its pyproject.toml, '
                f'e.g. [tool.dev_lab.oraclegc] locks = ["**/references.lock", "tests/baselines.lock"]'
            )
    return refused


def family_patterns(section: Mapping[str, Any]) -> dict[str, tuple[Pattern, ...]]:
    """The ``[oraclegc]`` section (family layer under the machine file): repo name -> its declared root patterns."""
    if set(section) - {'repos'} or not isinstance(section.get('repos', {}), dict):
        msg = f'[oraclegc] holds only repos.<name> = {{ roots = [...] }}, got {dict(section)!r}'
        raise PatternRefused(msg)
    repos = section.get('repos', {})
    return {name: patterns_of(table, f'{FAMILY_TABLE} {name}') for name, table in repos.items()}


def _show(checkout: Path, sha: str, path: str) -> str:
    shown = _git(checkout, 'show', f'{sha}:{path}')
    if shown.returncode != 0:
        msg = f'{checkout.name}: {sha[:12]}:{path} unreadable ({shown.stderr.strip()[-200:]})'
        raise RootsUnread(msg)
    return shown.stdout


def _roots_at(
    name: str, checkout: Path, sha: str, names: Sequence[str], family: Sequence[Pattern]
) -> dict[str, list[str]]:
    """Each file at *sha* that names roots -> the sha256s it names: locks whole, declared files by their key."""
    listed = _git(checkout, 'ls-tree', '-r', '--name-only', sha)
    if listed.returncode != 0:
        msg = (
            f'{name}: {sha[:12]} is not in the local checkout ({listed.stderr.strip()[-200:]}) -- '
            f'python -m dev_lab.dev.netverb -- git -C {checkout} fetch origin'
        )
        raise RootsUnread(msg)
    paths = listed.stdout.splitlines()
    patterns = list(family)
    globs: tuple[str, ...] = ()
    if 'pyproject.toml' in paths:
        own = tomllib.loads(_show(checkout, sha, 'pyproject.toml')).get('tool', {}).get('dev_lab', {})
        patterns += patterns_of(own.get('oraclegc'), f'{name}@{sha[:12]} {OWN_TABLE}')
        globs = declared_locks(own.get('oraclegc')) or ()
    found: dict[str, list[str]] = {}
    for path in paths:
        keys = [p.key for p in patterns if p.matches(path)]
        named = PurePosixPath(path).name in names or any(Pattern(g, 'sha256').matches(path) for g in globs)
        if named or path.endswith('.lock'):
            hits = _SHA256.findall(_DIGEST.sub('', _show(checkout, sha, path)))
            if hits or named:
                found[path] = hits
        elif keys:
            text = _show(checkout, sha, path)
            found[path] = [sha256 for key in keys for sha256 in _keyed(key).findall(text)]
    return found


def collect_roots(
    repos: Mapping[str, Path],
    forge: Forge,
    *,
    names: Sequence[str] = LOCK_NAMES,
    family: Mapping[str, Sequence[Pattern]] | None = None,
) -> tuple[dict[str, list[str]], int]:
    """Every sha256 any root file names on any branch of any repo -> where; and how many branches were read.

    Raises:
        RootsUnread: naming EVERY repo that could not be read (or declares a malformed pattern), after trying all.

    """
    family = {} if family is None else family
    roots: dict[str, list[str]] = {}
    unread: list[str] = []
    branches = 0
    for name, checkout in sorted(repos.items()):
        try:
            heads = forge.heads(name, checkout)
            for branch, sha in sorted(heads.items()):
                for path, named in _roots_at(name, checkout, sha, names, family.get(name, ())).items():
                    for sha256 in named:
                        roots.setdefault(sha256, []).append(f'{name}:{branch}:{path}')
            branches += len(heads)
        except RootsUnread as cause:
            unread.append(str(cause))
    if unread:
        msg = 'the root set would be partial, so no report was written:\n  ' + '\n  '.join(unread)
        raise RootsUnread(msg)
    return roots, branches


def _listed(rows: Iterable[Mapping[str, Any]]) -> tuple[list[Stored], list[str]]:
    stored: list[Stored] = []
    foreign: list[str] = []
    for row in rows:
        parts = PurePosixPath(row['Path']).parts
        if len(parts) == _KEY_SEGMENTS and parts[0] == OBJECTS_PREFIX and _SHA256.fullmatch(parts[1]):
            when = datetime.fromisoformat(str(row['ModTime']))
            stored.append(Stored(parts[1], int(row['Size']), when))
        else:
            foreign.append(row['Path'])
    return stored, foreign


def report(
    repos: Mapping[str, Path],
    forge: Forge,
    store: Store,
    *,
    now: datetime,
    names: Sequence[str] = LOCK_NAMES,
    family: Mapping[str, Sequence[Pattern]] | None = None,
) -> Report:
    """The roots first (a partial set raises before the store is asked), then the store against them."""
    roots, branches = collect_roots(repos, forge, names=names, family=family)
    rooted = tuple(sorted({where for named in roots.values() for where in named}))
    stored, foreign = _listed(store.files())
    held = {item.sha256 for item in stored}
    unreferenced = tuple(
        Unreferenced(item, (now - item.modified).total_seconds() / 86400)
        for item in sorted(stored, key=lambda s: s.modified)
        if item.sha256 not in roots
    )
    missing = tuple(Missing(sha, tuple(where)) for sha, where in sorted(roots.items()) if sha not in held)
    return Report(tuple(sorted(repos)), branches, tuple(stored), len(held & roots.keys()), unreferenced, missing,
                  tuple(sorted(foreign)), rooted)  # fmt: skip


def _mib(size: int) -> str:
    return f'{size / (1 << 20):.1f} MiB'


def render(found: Report, *, now: datetime) -> str:
    """The report as Markdown."""
    loose = sum(item.stored.bytes for item in found.unreferenced)
    lines = [
        f'# Oracle GC report (report-only) -- {now:%Y-%m-%dT%H:%M:%SZ}',
        '',
        f'- roots: {len(found.repos)} repos ({", ".join(found.repos)}), {found.branches} branches',
        f'- stored: {len(found.stored)} objects, {_mib(sum(item.bytes for item in found.stored))}',
        f'- referenced and held: {found.referenced}',
        f'- unreferenced: {len(found.unreferenced)} objects, {_mib(loose)}',
        f'- referenced but missing: {len(found.missing)}',
        f'- not an object key: {len(found.foreign)}',
        '',
        '## Unreferenced objects',
        '',
        '| sha256 | bytes | age (days) |',
        '|---|---:|---:|',
        *(f'| `{u.stored.sha256}` | {u.stored.bytes} | {u.age_days:.1f} |' for u in found.unreferenced),
        '',
        '## Referenced but missing',
        '',
        '| sha256 | named by |',
        '|---|---|',
        *(f'| `{m.sha256}` | {"<br>".join(m.named_by)} |' for m in found.missing),
        '',
        '## Not an object key',
        '',
        *(f'- `{path}`' for path in found.foreign),
        '',
        '## Rooted lock files',
        '',
        *(f'- `{where}`' for where in found.rooted),
    ]
    return '\n'.join(lines) + '\n'


@dataclass(frozen=True)
class _ObjectStore:
    """The declared object store's listing, through :class:`~dev_lab.dev.artifactstores.RcloneStore`."""

    tree: Path

    def files(self) -> list[dict[str, Any]]:
        objects = lock_objects(self.tree)
        if objects is None:
            msg = 'the family declares no object store ([storage] objects): there is nothing to collect'
            raise SystemExit(msg)
        return RcloneStore(objects.remote, '', objects.rclone).files('')


def main(argv: Sequence[str] | None = None) -> int:
    """``report [--lock NAME ...]``: write the report; exit 1 naming the unread repos when the roots are partial."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.oraclegc', description=(__doc__ or '').splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    verb = verbs.add_parser('report', help='write the report-only GC report; never deletes')
    verb.add_argument('--lock', action='append', help='a further lock basename; adds to every tracked object lock')
    verbs.add_parser('apply', help='refused: deleting is gated on an explicit lock list and the user ruling (D86)')
    args = parser.parse_args(argv)
    if args.verb == 'apply':
        refused = undeclared_locks(repos())
        if refused:
            emit('REFUSED: a delete needs every repo to declare its lock list:\n  ' + '\n  '.join(refused), err=True)
            return 1
        emit('REFUSED: deleting is not ruled yet (D86); run report and read its unreferenced list', err=True)
        return 1
    tree = Path.cwd()
    now = datetime.now(UTC)
    try:
        family = family_patterns(section('oraclegc'))
        found = report(
            repos(),
            GitForge(),
            _ObjectStore(tree),
            now=now,
            names=(*LOCK_NAMES, *cast('list[str]', args.lock or [])),
            family=family,
        )
    except RootsUnread as cause:
        emit(f'REFUSED: {cause}', err=True)
        return 1
    out = dated_log(tree, f'report-{now:%H%M%S}.md', base=declared_output(tree), kind=KIND)
    out.write_text(render(found, now=now), encoding='utf-8')
    emit(str(out))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

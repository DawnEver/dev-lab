"""``python -m dev_lab.dev.oraclegc report [--delete --confirm TOKEN]`` -- what the store holds that no lock names.

The family's ONE remote store (``[storage] objects``, :func:`dev_lab.dev.storage.lock_objects`) holds lock-named
objects only, at ``sha256/<hex>``, under a total cap (``[storage] objects_cap``; user rulings 2026-11-30, D386 U1).
A repo names the objects it needs by sha256 in a committed lock file (:data:`LOCK_NAMES`). The GC ROOTS are every
lock on EVERY branch and EVERY ``archive/*`` tag of EVERY family repo (``[repos]`` of the machine file; D86, D44):
a branch nobody has merged yet, and a tag that archives a finished migration, still need their objects.

``report`` lists the WHOLE store -- every key, whatever its prefix, because every byte counts against the cap --
and writes, under ``<output>/<yy>/<mm>/<dd>/oraclegc/``: the measured total against the cap, the objects and bytes
under each top-level prefix (and how much of each no lock names), the lock-named objects kept outside
``sha256/``, the sha256s a lock names that the store does not hold, and EXACTLY the keys ``--delete`` would
delete, with the confirmation token of that list. It never deletes.

``report --delete --confirm TOKEN`` deletes exactly that list (:mod:`dev_lab.dev._oraclegc_sweep`). Without
``--confirm`` it is refused; with a token that is not the CURRENT list's (the store or a lock moved since the report
that printed it) it is refused and a fresh report is written. A key carrying a lock-named sha256 -- under any
prefix -- is never deleted.

WHICH FILES NAME ROOTS. By default only :data:`LOCK_NAMES`, read whole. A repo whose objects are named by a field
in other tracked files declares them in its own pyproject, read at EACH ref (:data:`OWN_TABLE`, e.g.
``roots = [{ glob = "cases/**/*.toml", key = "sha256" }]``). A repo that cannot declare (a frozen one) is declared
for it in :data:`FAMILY_TABLE` of the FAMILY file (the config source's ``family.toml``), which every machine file
layers under it (:func:`lab_commons.config.section`); ``configcheck`` checks it there and refuses it in a host file.
Not a host file or a local table: a root set that differs per machine would make one box's garbage another box's
live object. Not dev-lab's pyproject: a member's name is a private fact a tracked public file does not hold. A
malformed pattern is :class:`PatternRefused`.

A PARTIAL ROOT SET IS REFUSED, never reported: a repo whose refs cannot be listed, or whose tip is not in the local
checkout, would make every object only it names look like garbage. :class:`RootsUnread` names each such repo and
its remedy, and no report is written -- so nothing can be deleted on it either.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any, Final, Protocol, cast

from lab_commons import launch as _door
from lab_commons.config import section
from lab_commons.home import repos
from lab_commons.log import emit

from dev_lab.dev import _oraclegc_sweep as _sweep
from dev_lab.dev.datedlog import dated_log, declared_output
from dev_lab.dev.netverb import run_network_verb

__all__ = [
    'FAMILY_TABLE',
    'LOCK_NAMES',
    'OWN_TABLE',
    'Forge',
    'GitForge',
    'Held',
    'Missing',
    'Pattern',
    'PatternRefused',
    'Report',
    'RootsUnread',
    'Store',
    'collect_roots',
    'family_patterns',
    'main',
    'patterns_of',
    'report',
]

#: The basenames of the files that name objects by sha256, at any depth of a tree: a case's references, and the
#: test and migration baselines (``tests/baselines.lock``, ``migration/baselines.lock``).
LOCK_NAMES: Final = ('references.lock', 'baselines.lock')
#: The report's kind: its leaf directory under the dated output tree.
KIND: Final = 'oraclegc'

_SHA256: Final = re.compile(r'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])')
#: A root ref as this checkout holds it once fetched: a branch of ``origin``, or an ``archive/*`` tag.
_REF: Final = re.compile(r'^([0-9a-f]{40})\trefs/(?:remotes/origin/(\S+)|(tags/archive/\S+))$', re.MULTILINE)
#: What is fetched before anything is listed: every branch (forced, as any fetch) and every archive tag.
_REFSPECS: Final = ('+refs/heads/*:refs/remotes/origin/*', 'refs/tags/archive/*:refs/tags/archive/*')
_GIT: Final = 'git'
_KEY: Final = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')
#: Where a repo declares its own root patterns, in its pyproject at each ref.
OWN_TABLE: Final = '[tool.dev_lab.oraclegc] roots'
#: Where the family declares them for a repo that cannot (a frozen one): the family file, rendered into every
#: machine file.
FAMILY_TABLE: Final = '[oraclegc.repos]'


class RootsUnread(RuntimeError):
    """One or more repos could not be read; the root set would be partial, so no report is written."""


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
    """Where a repo's root refs are read: ref name -> tip sha, every branch and ``archive/*`` tag it holds."""

    def refs(self, name: str, checkout: Path) -> Mapping[str, str]:
        """Every root ref of *name* on its forge; raises :class:`RootsUnread` when they cannot be listed."""
        ...


class Store(Protocol):
    """The object store, whole: its listing, and the one verb that removes keys from it."""

    def files(self) -> list[dict[str, Any]]:
        """``rclone lsjson -R`` rows (``Path``, ``Size``, ``ModTime``) of EVERY file, paths from the store root."""
        ...

    def delete(self, keys: Sequence[str], record: Path) -> None:
        """Delete exactly *keys* (written to *record*, the list the transport is handed)."""
        ...


@dataclass(frozen=True)
class GitForge:
    """The forge as ``git fetch origin`` of the branch heads and archive tags, then this checkout's own refs.

    FETCHED, THEN READ LOCALLY: what is listed is what is here. Listing the remote and expecting each tip to be
    local refused the whole report whenever a repo was pushed to between a fetch and the listing (measured
    2026-12-01: five runs in a row on a busy family).
    """

    #: How the fetch is run and how often it is tried (``None``: the network-verb door's own).
    run: Callable[..., Any] | None = None
    attempts: int | None = None

    def refs(self, name: str, checkout: Path) -> Mapping[str, str]:
        """Fetch through the network-verb door, then the fetched refs; a refused fetch or none is unread."""
        argv = [_GIT, '-C', str(checkout), 'fetch', '--no-tags', 'origin', *_REFSPECS]
        how: dict[str, Any] = {}
        if self.run is not None:
            how['run'] = self.run
        if self.attempts is not None:
            how['attempts'] = self.attempts
        done = run_network_verb(argv, **how)
        if not done.ok:
            msg = f'{name}: its branches and archive tags could not be fetched ({done.remedy})'
            raise RootsUnread(msg)
        listed = _git(
            checkout, 'for-each-ref', '--format=%(objectname)%09%(refname)', 'refs/remotes/origin', 'refs/tags/archive'
        )
        found = {head or tag: sha for sha, head, tag in _REF.findall(listed.stdout) if head != 'HEAD'}
        if listed.returncode != 0 or not found:
            msg = f'{name}: origin holds no branch this checkout could list ({listed.stderr.strip()[-200:]})'
            raise RootsUnread(msg)
        return found


@dataclass(frozen=True)
class Held:
    """One file the store holds: its *key* from the store root, and the lock-named sha256s the key carries."""

    key: str
    bytes: int
    modified: datetime
    named: tuple[str, ...] = ()

    @property
    def prefix(self) -> str:
        """The key's first segment (``sha256``, ``results``, ...); a file at the root is its own prefix."""
        return self.key.split('/', 1)[0]


@dataclass(frozen=True)
class Missing:
    """A sha256 a lock names that the store does not hold, with every place naming it."""

    sha256: str
    named_by: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    """What the store holds against what the family names."""

    repos: tuple[str, ...]
    refs: int
    held: tuple[Held, ...]
    missing: tuple[Missing, ...]

    @property
    def unnamed(self) -> tuple[Held, ...]:
        """Every file whose key carries no lock-named sha256: what ``--delete`` deletes, and nothing else."""
        return tuple(item for item in self.held if not item.named)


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
    if held is None or set(held) - {'roots'} or not isinstance(roots, list):
        msg = f'{where}: the table holds only roots = [{{ glob = ..., key = ... }}, ...], got {table!r}'
        raise PatternRefused(msg)
    return tuple(_pattern(entry, where) for entry in cast('list[object]', roots))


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
    if 'pyproject.toml' in paths:
        own = tomllib.loads(_show(checkout, sha, 'pyproject.toml')).get('tool', {}).get('dev_lab', {})
        patterns += patterns_of(own.get('oraclegc'), f'{name}@{sha[:12]} {OWN_TABLE}')
    found: dict[str, list[str]] = {}
    for path in paths:
        keys = [p.key for p in patterns if p.matches(path)]
        if PurePosixPath(path).name in names:
            found[path] = _SHA256.findall(_show(checkout, sha, path))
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
    """Every sha256 any root file names on any root ref of any repo -> where; and how many refs were read.

    Raises:
        RootsUnread: naming EVERY repo that could not be read (or declares a malformed pattern), after trying all.

    """
    family = {} if family is None else family
    roots: dict[str, list[str]] = {}
    unread: list[str] = []
    count = 0
    for name, checkout in sorted(repos.items()):
        try:
            refs = forge.refs(name, checkout)
            for ref, sha in sorted(refs.items()):
                for path, named in _roots_at(name, checkout, sha, names, family.get(name, ())).items():
                    for sha256 in named:
                        roots.setdefault(sha256, []).append(f'{name}:{ref}:{path}')
            count += len(refs)
        except RootsUnread as cause:
            unread.append(str(cause))
    if unread:
        msg = 'the root set would be partial, so no report was written:\n  ' + '\n  '.join(unread)
        raise RootsUnread(msg)
    return roots, count


def _held(rows: Iterable[Mapping[str, Any]], roots: Mapping[str, object]) -> tuple[Held, ...]:
    """Each listed file with the lock-named sha256s its key carries, at ANY depth and under ANY prefix."""
    return tuple(
        Held(
            str(row['Path']), int(row['Size']), datetime.fromisoformat(str(row['ModTime'])),
            tuple(sha for sha in dict.fromkeys(_SHA256.findall(str(row['Path']))) if sha in roots),
        )
        for row in sorted(rows, key=lambda row: str(row['Path']))
    )  # fmt: skip


def report(
    repos: Mapping[str, Path],
    forge: Forge,
    store: Store,
    *,
    names: Sequence[str] = LOCK_NAMES,
    family: Mapping[str, Sequence[Pattern]] | None = None,
) -> Report:
    """The roots first (a partial set raises before the store is asked), then the whole store against them."""
    roots, refs = collect_roots(repos, forge, names=names, family=family)
    held = _held(store.files(), roots)
    there = {sha for item in held for sha in item.named}
    missing = tuple(Missing(sha, tuple(where)) for sha, where in sorted(roots.items()) if sha not in there)
    return Report(tuple(sorted(repos)), refs, held, missing)


def main(
    argv: Sequence[str] | None = None,
    *,
    family_repos: Mapping[str, Path] | None = None,
    forge: Forge | None = None,
    store: Store | None = None,
    cap: int | None = None,
    tree: Path | None = None,
) -> int:
    """``report [--lock NAME ...] [--delete --confirm TOKEN]``; exit 0 done, 1 roots partial, 2 refused."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.oraclegc', description=(__doc__ or '').splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    verb = verbs.add_parser('report', help='write the report; deletes only with --delete --confirm TOKEN')
    verb.add_argument('--lock', action='append', help=f'a lock basename (default {", ".join(LOCK_NAMES)})')
    verb.add_argument('--delete', action='store_true', help='delete exactly what the report lists as unnamed')
    verb.add_argument('--confirm', default='', metavar='TOKEN', help='the token the report prints for that list')
    args = parser.parse_args(argv)
    if args.confirm and not args.delete:
        parser.error('--confirm belongs to --delete')
    tree = Path.cwd() if tree is None else tree
    now = datetime.now(UTC)
    try:
        if store is None:
            bucket = _sweep.Bucket.declared(tree)
            store, cap = bucket, bucket.objects.cap
        found = report(
            repos() if family_repos is None else family_repos, GitForge() if forge is None else forge, store,
            names=tuple(args.lock or LOCK_NAMES), family=family_patterns(section('oraclegc')),
        )  # fmt: skip
    except RootsUnread as cause:
        emit(f'REFUSED: {cause}', err=True)
        return 1
    except _sweep.Refused as cause:
        emit(f'REFUSED: {cause}', err=True)
        return 2
    out = dated_log(tree, f'report-{now:%H%M%S}.md', base=declared_output(tree), kind=KIND)
    out.write_text(_sweep.render(found, now=now, cap=cap), encoding='utf-8')
    for line in (*_sweep.summary(found, cap=cap), str(out)):
        emit(line)
    if not args.delete:
        return 0
    try:
        count = _sweep.delete(found, store, args.confirm, record=out.with_name(f'deleted-{now:%H%M%S}.txt'))
    except _sweep.Refused as refused:
        emit(f'REFUSED: {refused} -- the list and its token are in {out}', err=True)
        return 2
    emit(f'deleted {count} object(s) no lock names; the list is {out.with_name(f"deleted-{now:%H%M%S}.txt")}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

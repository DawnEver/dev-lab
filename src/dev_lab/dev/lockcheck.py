"""PIN -- the reading that a commit COMMITS its lock and holds nothing below the newest unreasoned.

User ruling 2026-10-17, superseding the same day's "dependencies float": floating broke a consumer with no
commit of its own (lab-commons renamed a module, and every venv that resolved the new tip broke), and a host's
queue refused a declaration its newer kit did not know. So every family repo COMMITS ``uv.lock`` and every
install is ``uv sync --frozen`` from it (:mod:`dev_lab.dev.dep`, the served venvs): a commit's code and its
exact dependencies are tested together and identical on every host. The lock is the reproducibility.

A COMMIT IS REFUSED (:func:`lock_problems`, judged at a sha, never a dirty working tree) when

* it commits no ``uv.lock``;
* it HOLDS a requirement below the newest -- an upper bound (``<``, ``<=``), an exact pin (``==``, ``===``,
  ``~=``) or a git requirement or source at a ref -- with no reason: a comment on its line or the comment line
  above (:func:`unreasoned_holds`, reading only the real requirement tables, by a TOML parse). A reasoned range
  is the one way to stay below latest (e.g. ``<3.14``: pyo3 ABI);
* it commits Rust (a ``Cargo.toml``) without a root ``rust-toolchain.toml`` pinning ONE exact version, never a
  channel name like ``stable`` (user ruling 2026-10-25: the toolchain is pinned exactly like the lock;
  :func:`toolchain_problems`).

All read git objects only and never touch the network.

THE PIN IS THE FORGE'S ALONE (user rulings 2026-10-22 and 2026-10-24); a ``pr/*`` head published or marked ready
is read only for holding INTEGRATION'S lock (:func:`dev_lab.dev.prcurrent.lock_differs`), never for freshness
against the floated siblings' heads, which is integration's to carry (2026-11-30). The forge judges the PIN in
the repo's own suite (:mod:`dev_lab.dev.famtests.lockpin`, at the checked-out ``HEAD``), and a PR head's
lock as ONE status, ``lock/lag`` (:mod:`dev_lab.dev.forgeheadgate`): it renders from its manifest
(:func:`unrendered`) and pins no floated sibling past the window -- a PR never chases the lock.
The serve tick keeps integration at the newest resolution itself through a relock pull request
(:mod:`dev_lab.dev.relock`), reading :func:`stale` -- the one staleness reading, of the lock, of the toolchain
against :func:`newest_stable` and of the uv pin against :func:`newest_uv` --
and a lane takes it with ``forge sync``.
"""

from __future__ import annotations

import re
import shutil
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

import lab_commons.launch as _door

from dev_lab.dev.forge import _GIT
from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.netverb import Report, run_network_verb
from dev_lab.dev.uvfollow import due

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = [
    'DOOR', 'FRESHENED', 'LOCK', 'NOT_RENDERED', 'REMEDY', 'RUST_RELEASES', 'TOOLCHAIN', 'UNRESOLVED', 'UV_PIN',
    'UV_RELEASES',
    'lock_problems', 'mount_submodules', 'newest_stable', 'newest_uv', 'pin_stable', 'pin_uv', 'refreshable', 'stale',
    'toolchain_problems', 'unreasoned_holds', 'unrendered', 'uv_due', 'uv_policy', 'uv_version',
]  # fmt: skip

#: The lockfile every family repo commits.
LOCK: Final = 'uv.lock'
#: How every :func:`unrendered` sentence for a lock its manifest no longer renders begins.
NOT_RENDERED: Final = f'{LOCK} does not render from pyproject.toml'
#: The Rust toolchain pin every repository committing Rust carries at its root.
TOOLCHAIN: Final = 'rust-toolchain.toml'

#: Where THE uv that writes every lock in the family is pinned, relative to dev-lab's root: a data file the relock
#: rewrites, never Python source. ``uv.lock``'s ``revision`` line is the WRITER'S format, so two uv releases relocking
#: the same pins churn it and conflict (measured 2026-10-27: 0.12.5 on the Windows box, 0.12.23 .. 0.13.5 across six
#: Ada accounts). One file, not a ``[tool.uv] required-version`` per pyproject: the door that writes locks and the
#: deploys that install uv all live here, so this file moves the whole family; the forge keeps it at the newest
#: release (:func:`newest_uv`, user directive 2026-11-05).
UV_PIN: Final = 'src/dev_lab/dev/uv.toml'
#: The pinned inputs the forge keeps at the newest; a :func:`stale` sentence naming one is :func:`refreshable`.
FRESHENED: Final = (LOCK, TOOLCHAIN, UV_PIN)
#: Where uv's releases are tagged; :func:`newest_uv` reads the highest ``X.Y.Z`` tag there.
UV_RELEASES: Final = 'https://github.com/astral-sh/uv'
#: Where Rust's stable releases are tagged; :func:`newest_stable` reads the highest ``X.Y.Z`` tag there.
RUST_RELEASES: Final = 'https://github.com/rust-lang/rust'
#: How every :func:`stale` sentence for a resolution that could not run begins -- a refusal, never an admission.
UNRESOLVED: Final = 'the newest resolution could not run'
#: The one remedy for a missing or stale lock.
#: The door, never a bare ``uv lock --upgrade``: an agent guard refuses a bare dependency mutation, so a
#: remedy naming one would be a refusal pointing at another refusal.
DOOR: Final = '<venv python> -m dev_lab.dev.dep --lock-upgrade [ROOT]'
REMEDY: Final = (
    f'run `{DOOR}` (`uv lock --upgrade`, then a frozen sync of that checkout), then fix, test and commit {LOCK}'
    ' (a hold below the newest names its reason)'
)
#: How long one resolution may take, in seconds: a cold cache resolving every source is the slow case.
RESOLVE_TIMEOUT_S: Final = 600.0

#: The change lines ``uv lock --dry-run`` prints, one per package it would move.
#: What ``uv lock --check`` says of a lock its manifest no longer renders.
_OUTDATED: Final = 'needs to be updated'
_CHANGE: Final = re.compile(r'^(?:Update|Add|Remove)\s+\S.*$', re.MULTILINE)
_QUOTED: Final = re.compile(r'"([^"\n]*)"|\'([^\'\n]*)\'')
_NAME: Final = re.compile(r'^\s*[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:\[[^\]]*\])?\s*(?P<rest>.*)$')
_CLAUSE: Final = re.compile(r'^\s*(?P<op>~=|===|==|!=|<=|>=|<|>)\s*[\w.*+!-]+\s*$')
#: The operators that keep a requirement BELOW the newest; a floor (``>=``, ``>``) or an exclusion does not.
_HOLDING: Final = frozenset({'<', '<=', '==', '===', '~='})
_CHANNEL: Final = re.compile(r'^(?P<lead>\s*channel\s*=\s*)["\'](?P<channel>[^"\'\n]*)["\']', re.MULTILINE)
_EXACT: Final = re.compile(r'^\d+\.\d+\.\d+$')
_UV_PINNED: Final = re.compile(r'^(?P<lead>version\s*=\s*)"(?P<version>[^"\n]*)"', re.MULTILINE)
#: A release tag ``ls-remote`` lists: ``<sha>\trefs/tags/0.13.7``; a pre-release tag has a suffix and never matches.
_UV_FOLLOW: Final = re.compile(r'^follow\s*=\s*"(?P<policy>[^"\n]*)"', re.MULTILINE)
#: The refusal of a held requirement, naming its door: the reason the hold is kept.
UNREASONED_HOLD: Final = (
    'holds a requirement below the newest with no reason -- say why in a # comment on its line or the line above'
)
_RELEASE_TAG: Final = re.compile(r'\trefs/tags/v?(?P<version>\d+\.\d+\.\d+)$', re.MULTILINE)


def _git(root: Path, *argv: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *argv],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=120,
        env=env,
    )
    return done.returncode, done.stdout


def _holds(text: str) -> bool:
    """Whether quoted *text* is a requirement (or a bare specifier set) that keeps something below the newest."""
    named = _NAME.match(text)
    rest = (named['rest'] if named else text).split(';', 1)[0].strip()
    if rest.startswith('@'):
        url = rest[1:].strip()
        return url.startswith('git+') and '@' in url.removeprefix('git+').split('://', 1)[-1].split('#', 1)[0]
    if not rest:
        return False
    clauses = [_CLAUSE.match(clause) for clause in rest.split(',')]
    return all(clauses) and any(clause['op'] in _HOLDING for clause in clauses if clause)


def _requirement_texts(manifest: str) -> tuple[frozenset[str], frozenset[str]]:
    """The strings of *manifest*'s REAL requirement tables, and the refs its git sources pin.

    Read by a TOML parse, never a line scan: a requirement quoted in a CI step's ``run = '''...'''`` or any other
    table is text, not a dependency (hosts-config, 2026-12-07). The tables: ``project.requires-python``,
    ``project.dependencies``, ``project.optional-dependencies``, ``dependency-groups``, ``tool.uv``'s
    ``constraint-dependencies``/``override-dependencies``/``dev-dependencies`` and its ``sources`` (a git source's
    ``rev`` or ``tag`` is a hold).
    """
    data: dict[str, Any] = tomllib.loads(manifest)
    project: dict[str, Any] = data.get('project', {})
    uv: dict[str, Any] = data.get('tool', {}).get('uv', {})
    lists: list[Any] = [project.get('dependencies', []), *project.get('optional-dependencies', {}).values()]
    lists += [*data.get('dependency-groups', {}).values()]
    lists += [uv.get(key, []) for key in ('constraint-dependencies', 'override-dependencies', 'dev-dependencies')]
    texts: set[str] = set()
    for rows in lists:
        texts |= (
            {str(one) for one in cast('list[object]', rows) if isinstance(one, str)}
            if isinstance(rows, list)
            else set()
        )
    if isinstance(project.get('requires-python'), str):
        texts.add(project['requires-python'])
    pins: set[str] = set()
    for one in cast('dict[str, object]', uv.get('sources', {})).values():
        for row in cast('list[object]', one) if isinstance(one, list) else [one]:
            if isinstance(row, dict) and 'git' in row:
                table = cast('dict[str, object]', row)
                pins |= {str(table[key]) for key in ('rev', 'tag') if isinstance(table.get(key), str)}
    return frozenset(texts), frozenset(pins)


_MULTILINE_STRING: Final = re.compile(r"'''|\"\"\"")


def unreasoned_holds(manifest: str) -> tuple[str, ...]:
    """Every requirement of pyproject text *manifest* held below the newest with no reason, as ``line N: <text>``.

    Only a requirement of a real requirement table counts (:func:`_requirement_texts`); a line inside a multi-line
    string is never one. A reason is a ``#`` comment on the requirement's own line or the line above it.
    """
    try:
        texts, pins = _requirement_texts(manifest)
    except tomllib.TOMLDecodeError as broken:
        return (f'pyproject.toml is not TOML ({broken}), so no requirement can be read:',)
    lines = manifest.splitlines()
    found: list[str] = []
    inside = False
    for index, line in enumerate(lines):
        quotes = len(_MULTILINE_STRING.findall(line))
        if inside or line.lstrip().startswith('#'):
            inside ^= quotes % 2 == 1
            continue
        inside = quotes % 2 == 1
        for match in _QUOTED.finditer(line):
            text = match[1] if match[1] is not None else match[2]
            if not (text in pins or (text in texts and _holds(text))):
                continue
            above = lines[index - 1].lstrip() if index else ''
            if '#' not in line[match.end() :] and not above.startswith('#'):
                found.append(f'line {index + 1}: "{text}"')
    return tuple(found)


def mount_submodules(root: Path, tree: Path) -> None:
    """Give *tree* every submodule its commit records, each an INDEPENDENT clone of *root*'s checkout of it.

    A path dependency may point into a submodule (a product's engine crate, plan C5), so the tree resolved must
    hold it. `git submodule update` inside a linked worktree writes the submodule's SHARED git state (its
    ``core.worktree``) and strands every other checkout of it; a ``--shared`` clone writes nothing shared.
    """
    _, listing = _git(tree, 'ls-tree', '-r', 'HEAD')
    for line in listing.splitlines():
        meta, _, path = line.partition('	')
        mode, _, gitlink = meta.split()
        if mode != '160000':
            continue
        source, target = root / path, tree / path
        if not (source / '.git').exists():
            msg = f'{path} is not initialized in {root}; run `git submodule update --init` there to resolve this sha'
            raise OSError(msg)
        if target.is_dir() and not any(target.iterdir()):
            target.rmdir()  # git leaves an empty directory at an uninitialized submodule
        bare = unlocated()
        code, _ = _git(root, 'clone', '--quiet', '--no-checkout', '--shared', str(source), str(target), env=bare)
        if code == 0:
            code, _ = _git(target, 'checkout', '--quiet', gitlink, env=bare)
        if code != 0:
            msg = f'cannot mount submodule {path} at {gitlink[:12]} to resolve this sha'
            raise OSError(msg)


def _dry_run(tree: Path) -> Report:
    uv = shutil.which('uv') or 'uv'
    return run_network_verb([uv, 'lock', '--upgrade', '--dry-run'], cwd=tree, timeout=RESOLVE_TIMEOUT_S)


def _lock_check(tree: Path) -> Report:
    """``uv lock --check``; an attempt that found the lock out of date is the answer, so it is never retried."""
    uv = shutil.which('uv') or 'uv'
    return run_network_verb(
        [uv, 'lock', '--check'],
        cwd=tree,
        timeout=RESOLVE_TIMEOUT_S,
        before_retry=lambda attempt: _OUTDATED not in attempt.output,
    )


def unrendered(tree: Path, *, check: Callable[[Path], Report] = _lock_check) -> str | None:
    """Why *tree*'s :data:`LOCK` does not render from its ``pyproject.toml``, or ``None`` when it does.

    The lock's VALIDITY, not its freshness: a manifest edit left unrelocked. A check that could not run is a
    sentence beginning :data:`UNRESOLVED`, so it refuses rather than admits.
    """
    try:
        report = check(tree)
    except OSError as why:
        return f'{UNRESOLVED}: {why}'
    if report.ok:
        return None
    output = report.attempts[-1].output if report.attempts else ''
    tail = ' | '.join(line.strip() for line in output.strip().splitlines()[-2:])
    if _OUTDATED in output:
        return f'{NOT_RENDERED}: run `{DOOR}`, then commit {LOCK} ({tail})'
    return f'{UNRESOLVED} ({report.remedy}): {tail}'


def _release_tags(repository: str) -> Report:
    """``git ls-remote --tags --refs`` of *repository* through the network door: no API token, no rate limit."""
    return run_network_verb([_GIT, 'ls-remote', '--tags', '--refs', repository], timeout=RESOLVE_TIMEOUT_S)


def _newest_tag(report: Report, repository: str, what: str) -> str:
    """The highest ``X.Y.Z`` release tag *report* lists; RAISES naming *repository* when it lists none."""
    output = report.attempts[-1].output if report.attempts else ''
    versions = [tuple(int(part) for part in found['version'].split('.')) for found in _RELEASE_TAG.finditer(output)]
    if not report.ok or not versions:
        msg = f'{repository} listed no {what} release ({report.remedy}): {output.strip()[-200:]}'
        raise OSError(msg)
    return '.'.join(str(part) for part in max(versions))


def newest_stable(*, check: Callable[[], Report] = lambda: _release_tags(RUST_RELEASES)) -> str:
    """The newest stable Rust release (``1.99.1``): the highest release tag of :data:`RUST_RELEASES`; RAISES on none.

    Never ``rustup check`` (#996): it names the newest stable only on a host with a ``stable`` toolchain installed,
    and a host carrying only the version-named toolchain its pin renders -- the retention pass removes every
    unpinned one -- printed no stable line, so the relock failed after it had rewritten ``uv.lock``.
    """
    return _newest_tag(check(), RUST_RELEASES, 'Rust')


def newest_uv(*, check: Callable[[], Report] = lambda: _release_tags(UV_RELEASES)) -> str:
    """The newest uv release (``0.13.7``) among the tags *check* lists; RAISES on none."""
    return _newest_tag(check(), UV_RELEASES, 'uv')


def uv_version(root: Path | None = None) -> str:
    """The uv *root* pins at :data:`UV_PIN` when it carries one (a dev-lab checkout), else this dev-lab's own."""
    path = _pin_path(root)
    found = _UV_PINNED.search(path.read_text(encoding='utf-8'))
    if found is None:
        msg = f'{path} pins no uv `version = "X.Y.Z"`'
        raise ValueError(msg)
    return found['version']


def _pin_path(root: Path | None) -> Path:
    pin = root / UV_PIN if root is not None else None
    return pin if pin is not None and pin.is_file() else Path(__file__).with_name('uv.toml')


def uv_policy(root: Path | None = None) -> str:
    """The uv auto-update policy *root*'s :data:`UV_PIN` declares (``follow``), read like :func:`uv_version`."""
    path = _pin_path(root)
    found = _UV_FOLLOW.search(path.read_text(encoding='utf-8'))
    if found is None:
        msg = f'{path} declares no uv `follow = "minor"|"patch"`'
        raise ValueError(msg)
    return found['policy']


def uv_due(root: Path | None, newest: str) -> str:
    """The uv *root*'s pin should be at given the *newest* release, under its declared :func:`uv_policy`."""
    return due(uv_version(root), newest, uv_policy(root))


def pin_uv(tree: Path, version: str, sums: Mapping[str, str]) -> None:
    """Rewrite *tree*'s :data:`UV_PIN` to *version* AND that release's per-platform *sums*, every other line kept.

    The digests move with the version in the same change (:mod:`dev_lab.dev.uvrelease`): a pin naming a version
    its ``[sha256]`` does not describe would install nothing, or the wrong archive.
    """
    path = tree / UV_PIN
    text = _UV_PINNED.sub(lambda m: f'{m["lead"]}"{version}"', path.read_text(encoding='utf-8'), count=1)
    head = text.split('\n[sha256]\n', 1)[0].rstrip('\n')
    table = '\n'.join(f'{key} = "{digest}"' for key, digest in sorted(sums.items()))
    path.write_text(f'{head}\n\n[sha256]\n{table}\n', encoding='utf-8')


def _channel(text: str) -> str | None:
    found = _CHANNEL.search(text)
    return found['channel'] if found else None


def toolchain_problems(root: Path, sha: str) -> tuple[str, ...]:
    """Why commit *sha* of *root* does not pin one exact Rust toolchain, one sentence; empty without Rust."""
    _, names = _git(root, 'ls-tree', '-r', '--name-only', sha)
    if not any(name.rsplit('/', 1)[-1] == 'Cargo.toml' for name in names.splitlines()):
        return ()
    if _git(root, 'cat-file', '-e', f'{sha}:{TOOLCHAIN}')[0] != 0:
        return (f'{sha[:12]} commits Rust but no {TOOLCHAIN}: its toolchain would be whatever is installed',)
    channel = _channel(_git(root, 'show', f'{sha}:{TOOLCHAIN}')[1])
    if channel is None or not _EXACT.match(channel):
        return (f'{sha[:12]} {TOOLCHAIN} pins channel "{channel}", not one exact version like "1.99.1"',)
    return ()


def pin_stable(tree: Path, version: str) -> None:
    """Rewrite the channel of *tree*'s :data:`TOOLCHAIN` to *version*, every other line as it was."""
    path = tree / TOOLCHAIN
    text = path.read_text(encoding='utf-8')
    path.write_text(_CHANNEL.sub(lambda m: f'{m["lead"]}"{version}"', text, count=1), encoding='utf-8')


def refreshable(sentence: str) -> bool:
    """Whether a :func:`stale` sentence names a :data:`FRESHENED` input the dependency door moves."""
    return sentence.startswith(tuple(f'{path} is not the newest ' for path in FRESHENED))


def stale(
    tree: Path,
    *,
    resolve: Callable[[Path], Report] = _dry_run,
    stable: Callable[[], str] = newest_stable,
    uv: Callable[[], str] = newest_uv,
) -> tuple[str, ...]:
    """Why a :data:`FRESHENED` input of *tree* is not at the newest, one sentence each; empty when none is.

    A resolution that could not run is one sentence carrying its diagnosis, so it refuses rather than admits.
    The toolchain is read against *stable* only where *tree* pins one, and the uv pin against *uv* only where
    *tree* carries :data:`UV_PIN` (dev-lab itself).
    """
    try:
        report = resolve(tree)
    except OSError as why:
        return (f'{UNRESOLVED}: {why}',)
    output = report.attempts[-1].output if report.attempts else ''
    if not report.ok:
        tail = ' | '.join(line.strip() for line in output.strip().splitlines()[-4:])
        return (f'{UNRESOLVED} ({report.remedy}): {tail}',)
    found = tuple(f'{LOCK} is not the newest resolution: {change.strip()}' for change in _CHANGE.findall(output))
    return found + _toolchain_stale(tree, stable) + _uv_stale(tree, uv)


def _toolchain_stale(tree: Path, stable: Callable[[], str]) -> tuple[str, ...]:
    if not (tree / TOOLCHAIN).is_file():
        return ()
    try:
        newest = stable()
    except OSError as why:
        return (f'the newest stable toolchain could not be read: {why}',)
    pinned = _channel((tree / TOOLCHAIN).read_text(encoding='utf-8'))
    return () if pinned == newest else (f'{TOOLCHAIN} is not the newest stable: {pinned} -> {newest}',)


def _uv_stale(tree: Path, uv: Callable[[], str]) -> tuple[str, ...]:
    if not (tree / UV_PIN).is_file():
        return ()
    try:
        newest = uv()
    except OSError as why:
        return (f'the newest uv release could not be read: {why}',)
    pinned, wanted = uv_version(tree), uv_due(tree, newest)
    return () if pinned == wanted else (f'{UV_PIN} is not the newest uv: {pinned} -> {wanted}',)


def lock_problems(root: Path, sha: str) -> tuple[str, ...]:
    """Why commit *sha* of *root* may not be pushed, one sentence each; empty when its lock is pinned."""
    if _git(root, 'cat-file', '-e', f'{sha}:{LOCK}')[0] != 0:
        return (f'{sha[:12]} commits no {LOCK}: its environment would be whatever resolves on the day',)
    _, manifest = _git(root, 'show', f'{sha}:pyproject.toml')
    holds = tuple(f'{hold} {UNREASONED_HOLD}' for hold in unreasoned_holds(manifest))
    return holds + toolchain_problems(root, sha)

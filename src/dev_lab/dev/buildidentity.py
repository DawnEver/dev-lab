"""NATIVE BUILD IDENTITY: an editable path dependency is named by a hash of its BUILD INPUTS, never its version.

A path dependency built by maturin carries a fixed version (``<product>_native==0.0.0``), so two binaries built
from two Rust trees shared one env key and the run cache cited a FAIL of a stale native (v1 #1 64287, after F7).
A NATIVE is exactly that: a source whose ``pyproject.toml`` builds with maturin (:func:`built_by_maturin`). A source
built by hatchling or setuptools stays pure Python even beside a cargo workspace (dev-lab's own root, whose workspace
builds a standalone binary): called native, its identity hashed every tracked file, so each ``.py`` edit refused
``verify`` until a ``dep --sync`` that built nothing, and moved the env key.
The identity of a build is :func:`identity` of its inputs root (:func:`inputs_root`: the whole cargo workspace
when the source sits in one, its ``Cargo.lock`` included): the TRACKED files' contents, dirty edits included, and
those of every file outside that root the binary holds (:func:`identity`) -- never an mtime (a touch is no change)
and never a commit (the same inputs on another commit are the same build).

A NATIVE build is fixed when it is built, so its identity is STAMPED into its ``.dist-info`` (:data:`STAMP`) by
``dep`` (:func:`declared` read before the build, :func:`stamp` after it); a reinstall that dropped the stamp reads
:data:`UNSTAMPED`. The env key carries each native's stamp (:func:`keyed_lines`, read by
:func:`dev_lab.dev.verdictenv.verdict_manifest`), so the run cache, keyed by it, never cites a run of another build.
A pure-Python editable is imported live and fixed by no build, so its line stays as it is -- hashing its tree on every
key read cost a whole checkout per call (dev-lab #1212: a tree importing dev-lab editable timed its workers out).
:func:`refusal` stops ``verify`` while an installed native's stamp differs from its tree's identity, naming the door
``dep --sync``. A hosted CI job has no ``dep`` seat: its rendered ``uv sync`` runs through :func:`synced`
(``python -m dev_lab.dev.buildidentity -- uv sync ...``), the reinstall and stamp ``dep --sync`` applies (v1 #1274).
A cluster run shares one lock-keyed env across shas and builds each native into its own flat ``--target`` directory,
keyed by its inputs (lab-commons ``[tool.lab_commons.hpc] native``): :func:`stamp_target` stamps it right after its
build and :func:`target_refusal` gates every sha's tree on it -- ``--stamp-target`` / ``--check-target``, the
declared ``native.stamp`` / ``native.check`` doors (user ruling D196 A).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Iterable
from importlib import metadata
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.harness import child_env
from dev_lab.dev.venvpointer import HOME, POINTER

_Editable = tuple[str, metadata.Distribution, Path, bool]


__all__ = [
    'SOURCE', 'STAMP', 'UNSTAMPED', 'built_by_maturin', 'declared', 'identity', 'inputs_root', 'installed',
    'keyed_lines', 'main',
    'native_suffix', 'outside',
    'refusal', 'reinstall', 'sources', 'stamp', 'stamp_target',
    'stamped', 'synced', 'target_refusal',
]  # fmt: skip

#: The file in an editable native's ``.dist-info`` naming the identity of the inputs it was built from.
STAMP: Final = 'BUILD_IDENTITY'
#: The file in a FETCHED native's ``.dist-info`` naming the source tree its wheel was built from
#: (:mod:`dev_lab.dev.nativeprebuilt`): a wheel install is no editable one, yet it is judged as that tree's build.
SOURCE: Final = 'BUILD_SOURCE'
#: The identity of a native nobody stamped: built outside ``dep``, or reinstalled since.
UNSTAMPED: Final = 'unstamped'
_CHARS: Final = 16
#: Directories an untracked tree's walk never reads: build output, VCS state and the checkout's environments are no
#: build input (a sync's own environment -- its held ``build.lock`` among them -- moved the identity it builds by).
_NOT_INPUTS: Final = frozenset({'target', '.git', '__pycache__', POINTER, HOME})


def _normalized(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


def built_by_maturin(pyproject: str | None) -> bool:
    """Whether a ``pyproject.toml`` text (``None``: absent) builds with maturin: the one mark of a native."""
    if pyproject is None:
        return False
    try:
        system = tomllib.loads(pyproject).get('build-system', {})
    except tomllib.TOMLDecodeError:
        return False
    backend = system.get('build-backend') if isinstance(system, dict) else None
    return isinstance(backend, str) and backend.split('.')[0] == 'maturin'


def inputs_root(source: Path) -> tuple[Path, bool]:
    """The directory *source* is built from, and whether that build is native (:func:`built_by_maturin`).

    The nearest ancestor (or *source* itself) whose ``Cargo.toml`` declares ``[workspace]``, stopping at the git
    top; else *source* itself.
    """
    manifest = source / 'pyproject.toml'
    native = built_by_maturin(manifest.read_text(encoding='utf-8') if manifest.is_file() else None)
    for here in (source, *source.parents):
        cargo = here / 'Cargo.toml'
        if cargo.is_file() and '[workspace]' in cargo.read_text(encoding='utf-8'):
            return here, native
        if (here / '.git').exists():
            break
    return source, native


def _tracked(root: Path) -> list[str] | None:
    done = _door.run(
        [shutil.which('git') or 'git', '-C', str(root), 'ls-files', '-z', '--', '.'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    )
    return None if done.returncode else sorted(name for name in str(done.stdout).split('\0') if name)


#: A file one Rust source builds in, by its path from that source or, behind ``CARGO_MANIFEST_DIR``, from its crate.
_INCLUDED: Final = re.compile(
    r'include_(?:str|bytes)!\s*\(\s*(concat!\s*\(\s*env!\s*\(\s*"CARGO_MANIFEST_DIR"\s*\)\s*,\s*)?"([^"]+)"'
)


def _included(root: Path, name: str, source: str) -> set[str]:
    """The path from *root* of each file outside it that *source*, the Rust file *name*, includes."""
    here, found = Path(name).parent, set[str]()
    for in_crate, written in _INCLUDED.findall(source):
        base = here
        if in_crate:
            base = next((one for one in (here, *here.parents) if (root / one / 'Cargo.toml').is_file()), here)
        path = Path(os.path.normpath(base / written.lstrip('/') if in_crate else here / written)).as_posix()
        if path.startswith('../'):
            found.add(path)
    return found


def _ir_files(root: Path) -> tuple[set[str], str]:
    """The files of the IR the checkout around *root* declares, by their paths from *root*, and the declaration.

    A crate's build script renders that IR into the binary (``[tool.dev_lab.ir_schema]``, docs-src/dev/ir-schema.md):
    its version, its quantities, its modules and the terms file each enum reads.
    """
    top = next((one for one in root.parents if (one / 'pyproject.toml').is_file()), None)
    if top is None:
        return set(), ''
    try:
        tool = tomllib.loads((top / 'pyproject.toml').read_text(encoding='utf-8')).get('tool', {})
    except tomllib.TOMLDecodeError:
        return set(), ''
    table: dict[str, Any] = tool.get('dev_lab', {}).get('ir_schema') or {}
    modules = [str(one) for one in table.get('modules', {}).values()]
    named = [str(table[key]) for key in ('version_file', 'quantities') if key in table] + modules
    for module in modules:
        path = top / module
        with contextlib.suppress(OSError, tomllib.TOMLDecodeError):
            enums = tomllib.loads(path.read_text(encoding='utf-8')).get('enum', {}).values()
            named += [str(row['terms']) for row in enums if 'terms' in row]
    up = Path(os.path.relpath(top, root)).as_posix()
    return {f'{up}/{one}' for one in named}, json.dumps(table, sort_keys=True) if table else ''


def identity(root: Path) -> str:
    """The identity of the build inputs of *root*: the paths and current contents of its tracked files.

    With them, each file outside *root* the binary holds: what its Rust includes (:func:`_included`) and the IR its
    checkout declares (:func:`_ir_files`). A table changed there alone is another binary: named as the same one, a
    seat kept, or fetched, a native that computed with the old table. Outside git, every file under *root* but build
    output (:data:`_NOT_INPUTS`).
    """
    return _read(root)[0]


def outside(root: Path) -> list[str]:
    """The build inputs of *root* that lie outside it, by their paths from *root*: what :func:`identity` counts too."""
    return sorted(_read(root)[1])


def _read(root: Path) -> tuple[str, set[str]]:
    """:func:`identity` and :func:`outside`, of one reading."""
    names = _tracked(root)
    if names is None:
        names = sorted(
            p.relative_to(root).as_posix()
            for p in root.rglob('*')
            if p.is_file() and not _NOT_INPUTS & set(p.relative_to(root).parts)
        )
    beyond, declared_ir = _ir_files(root)
    digest = hashlib.sha256(declared_ir.encode())

    def fed(name: str) -> bytes:
        path = root / name
        data = path.read_bytes() if path.is_file() else None
        content = 'deleted' if data is None else hashlib.sha256(data).hexdigest()
        digest.update(f'{name}\0{content}\n'.encode())
        return data or b''

    for name in names:
        data = fed(name)
        if name.endswith('.rs') and b'include_' in data:
            beyond |= _included(root, name, data.decode('utf-8', 'replace'))
    for name in sorted(beyond):
        fed(name)
    return digest.hexdigest()[:_CHARS], beyond


def _source(dist: metadata.Distribution) -> Path | None:
    """The tree *dist* is built from: its editable path, or a fetched wheel's :data:`SOURCE`; else ``None``."""
    if fetched := (dist.read_text(SOURCE) or '').strip():
        return Path(fetched)
    try:
        url = json.loads(dist.read_text('direct_url.json') or '{}')
    except ValueError:
        return None
    if not url.get('dir_info', {}).get('editable') or not str(url.get('url', '')).startswith('file:'):
        return None
    return Path.from_uri(url['url'])


def _editables(distributions: Iterable[metadata.Distribution] | None, skip: str = '') -> Iterable[_Editable]:
    """``(normalized name, distribution, inputs root, native)`` of every editable path install but *skip*.

    THE FIRST OF A NAME IS THE ONE PYTHON IMPORTS (path order is import order): an environment that borrows another's
    packages also lists the lender's copy of what it installed itself, and that copy is neither judged nor keyed.
    """
    seen: set[str] = set()
    for dist in metadata.distributions() if distributions is None else distributions:
        name = _normalized(dist.metadata['Name'] or '')
        if name in seen:
            continue
        seen.add(name)
        if name and name != skip and (source := _source(dist)) is not None:
            yield (name, dist, *inputs_root(source))


def _installed_identity(dist: metadata.Distribution) -> str:
    return (dist.read_text(STAMP) or '').strip() or UNSTAMPED


def keyed_lines(distributions: Iterable[metadata.Distribution] | None = None, *, skip: str = '') -> dict[str, str]:
    """``{normalized name: '<name>==<version>+build.<stamp>'}`` of every editable NATIVE install but *skip*."""
    return {
        name: f'{dist.metadata["Name"]}=={dist.version}+build.{_installed_identity(dist)}'
        for name, dist, _root, native in _editables(distributions, skip)
        if native
    }


def stale(distributions: Iterable[metadata.Distribution] | None = None) -> list[tuple[metadata.Distribution, str]]:
    """Each editable native built from other inputs than its tree's, with the line :func:`refusal` names it by."""
    found: list[tuple[metadata.Distribution, str]] = []
    for _name, dist, root, native in _editables(distributions):
        if native and (built := _installed_identity(dist)) != (tree := identity(root)):
            where = _info(dist)
            found.append((dist, f'{dist.metadata["Name"]} at {where} (installed {built}, tree {tree} at {root})'))
    return found


def refusal(distributions: Iterable[metadata.Distribution] | None = None) -> str | None:
    """Why this environment's natives cannot be judged (built from other inputs than the tree's); ``None`` when not."""
    lines = [line for _dist, line in stale(distributions)]
    if not lines:
        return None
    return (
        f'verify: refused -- the installed native build is not the tree`s: {"; ".join(lines)}. A run here would judge '
        f'a binary of other inputs. Door: {sys.executable} -m dev_lab.dev.dep --sync (or --bootstrap <checkout>): '
        'it rebuilds and stamps it. A seat that holds native builds back needs neither: target only tests that do '
        'not import the native (a targeted run then proceeds, dev_lab.dev.nativescope), or push and read the '
        'native evidence on the forge parts (VERDICTS-FROM-THE-FORGE).'
    )


def sources(root: Path) -> dict[str, tuple[Path, str]]:
    """``{normalized name: (source, identity)}`` of *root*'s editable NATIVE path sources (``[tool.uv.sources]``).

    The root project counts too when it is itself native (a root pyproject over a cargo workspace): uv installs it
    editable, so :func:`refusal` judges it, and an unstamped root would refuse forever.
    """
    manifest = root / 'pyproject.toml'
    if not manifest.is_file():
        return {}
    doc = tomllib.loads(manifest.read_text(encoding='utf-8'))
    uv: dict[str, Any] = doc.get('tool', {}).get('uv', {})
    entries: dict[str, Any] = uv.get('sources', {})
    found: dict[str, tuple[Path, str]] = {}
    if isinstance(own := doc.get('project', {}).get('name'), str) and uv.get('package', True) is not False:
        inputs, native = inputs_root(root)
        if native:
            found[_normalized(own)] = (root, identity(inputs))
    for name, row in entries.items():
        entry = cast('dict[str, Any]', row) if isinstance(row, dict) else {}
        if entry.get('editable') and isinstance(path := entry.get('path'), str):
            inputs, native = inputs_root(root / path)
            if native:
                found[_normalized(name)] = (root / path, identity(inputs))
    return found


def declared(root: Path) -> dict[str, str]:
    """``{normalized name: identity}`` of *root*'s editable NATIVE path sources (:func:`sources`)."""
    return {name: built for name, (_source, built) in sources(root).items()}


def _site(prefix: Path) -> list[str]:
    return [str(p) for p in (prefix / 'Lib' / 'site-packages', *prefix.glob('lib/python*/site-packages'))]


def installed(prefix: Path) -> dict[str, str]:
    """``{normalized name: stamped identity}`` of the editable natives installed in the environment at *prefix*."""
    return {
        name: _installed_identity(dist)
        for name, dist, _root, native in _editables(metadata.distributions(path=_site(prefix)))
        if native
    }


def _info(dist: metadata.Distribution) -> Path:
    """Where *dist*'s ``.dist-info`` directory is: the one it was read from.

    Installers NORMALIZE its name (``pkg_native-0.1.0.dist-info`` for ``pkg-native``, the wheel rule: each run of
    ``-_.`` is one ``_``), so the normalized spelling is looked for first and the metadata name is the fallback.
    """
    site, name = Path(str(dist.locate_file(''))), dist.metadata['Name']
    wheel = re.sub(r'[-_.]+', '_', name)
    for spelled in (wheel, wheel.lower(), name):
        if (info := site / f'{spelled}-{dist.version}.dist-info').is_dir():
            return info
    return site / f'{name}-{dist.version}.dist-info'


def stamp(prefix: Path, identities: dict[str, str]) -> None:
    """Write each identity of *identities* into its distribution's ``.dist-info`` in the environment at *prefix*."""
    for dist in metadata.distributions(path=_site(prefix)):
        built = identities.get(_normalized(dist.metadata['Name'] or ''))
        if built is not None and (info := _info(dist)).is_dir():
            (info / STAMP).write_text(built, encoding='utf-8')


def native_suffix(prefix: Path) -> str:
    """What the natives stamped in the environment at *prefix* add to ``dep``'s key: a rebuild MOVES it."""
    stamps = installed(prefix)
    return ''.join(f'+native:{name}={built}' for name, built in sorted(stamps.items()))


def reinstall(live: Path, natives: dict[str, str]) -> list[str]:
    """The ``uv sync`` flags rebuilding each of *natives* whose inputs are not those *live*'s build carries.

    uv rebuilds a path dependency only when its cache keys say so; a native stamped from other inputs than the
    tree's is rebuilt by name, so a sync never reports "unchanged" over a stale native (v1 #1 67154).
    """
    carried = installed(live)
    return [f'--reinstall-package={name}' for name, built in natives.items() if carried.get(name) != built]


def stamped(then: Callable[[], int], prefix: Path, natives: dict[str, str]) -> Callable[[], int]:
    """*then*, followed -- when it succeeds -- by stamping *natives* into *prefix*, in the same seat.

    A declared native the stamp could not land on (absent from *prefix*, or its ``.dist-info`` unfound) fails the
    run naming it: a sync never publishes an environment verify would refuse as stale (v1 forge #1 76090).
    """

    def run() -> int:
        code = then()
        if code:
            return code
        stamp(prefix, natives)
        carried = installed(prefix)
        if missed := sorted(name for name, built in natives.items() if carried.get(name) != built):
            emit(
                f'REFUSED: dep: the declared native(s) {", ".join(missed)} are not installed stamped in {prefix} '
                'after the sync, so verify would refuse this environment as stale; it is not published. Check the '
                '[tool.uv.sources] path and the build log above, then rerun dep --sync.'
            )
            return 1
        return code

    return run


def synced(argv: list[str], *, root: Path, prefix: Path, run: Callable[[list[str]], int]) -> int:
    """*argv* (a ``uv sync`` into *prefix*) rebuilding each stale declared native of *root*, then stamping them.

    What ``dep --sync`` does to the natives (:func:`reinstall`, :func:`stamped`), for a seat with no ``dep``: a hosted
    job's sync built the native from uv's cache, never stamped, and verify refused it (v1 #1274). A repo declaring no
    native runs *argv* as is.
    """
    natives = declared(root)
    return stamped(lambda: run([*argv, *reinstall(prefix, natives)]), prefix, natives)()


def _in_target(target: Path, natives: dict[str, str]) -> dict[str, metadata.Distribution]:
    """``{normalized name: distribution}`` of each of *natives* installed in the flat directory *target*."""
    found = ((_normalized(d.metadata['Name'] or ''), d) for d in metadata.distributions(path=[str(target)]))
    return {name: dist for name, dist in found if name in natives}


def stamp_target(root: Path, target: Path) -> int:
    """Stamp each declared native of *root* built into the flat directory *target* with *root*'s identity.

    A declared native absent from *target* fails naming it: a build that stamps nothing would be refused by every
    check, so the build is refused instead.
    """
    natives = declared(root)
    built = _in_target(target, natives)
    for name, dist in built.items():
        (_info(dist) / STAMP).write_text(natives[name], encoding='utf-8')
    if missed := sorted(set(natives) - set(built)):
        emit(
            f'REFUSED: buildidentity: the declared native(s) {", ".join(missed)} of {root} are not installed in '
            f'{target}, so nothing was stamped for them. Check the native build command and its log.'
        )
        return 1
    return 0


def target_refusal(root: Path, target: Path) -> str | None:
    """Why the natives in the flat directory *target* are not *root*'s build (missing, unstamped or other inputs)."""
    natives = declared(root)
    built = _in_target(target, natives)
    lines = [
        f'{name} (installed {_installed_identity(built[name]) if name in built else "absent"}, tree {tree})'
        for name, tree in sorted(natives.items())
        if name not in built or _installed_identity(built[name]) != tree
    ]
    if not lines:
        return None
    return (
        f'REFUSED: the native build in {target} is not the tree`s at {root}: {"; ".join(lines)}. A run would judge a '
        'binary of other inputs. Absent or unstamped: the build or its stamp failed, read its log. Stamped for other '
        'inputs: another commit with the same key built it, so that key leaves out a file. Door: name that '
        'file in [tool.lab_commons.hpc] native = { inputs = [...] }, '
        'and this commit builds in a directory of its own; dev_lab.dev.famtests.nativekey.uncounted(root) lists what '
        'is missing. Never remove the directory: the runs of the other commit read it.'
    )


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.buildidentity -- uv sync ...``: :func:`synced` into this interpreter's environment."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.buildidentity', description=synced.__doc__)
    door = parser.add_mutually_exclusive_group()
    door.add_argument('--stamp-target', type=Path, help='stamp the natives built into this flat directory')
    door.add_argument('--check-target', type=Path, help='refuse unless this flat directory holds the tree`s natives')
    parser.add_argument('sync', nargs=argparse.REMAINDER, help='-- then the uv sync argv the job runs')
    args = parser.parse_args(argv)
    if args.stamp_target is not None:
        return stamp_target(Path.cwd(), args.stamp_target)
    if args.check_target is not None:
        if why := target_refusal(Path.cwd(), args.check_target):
            emit(why)
            return 1
        return 0
    sync = list(args.sync)
    sync = sync[1:] if sync[:1] == ['--'] else sync
    if sync[1:2] != ['sync']:
        parser.error('name the uv sync argv after --, e.g. -- uv sync --frozen')
    root, prefix = Path.cwd(), Path(sys.prefix)
    env = child_env({'UV_PROJECT_ENVIRONMENT': str(prefix)})

    def run(command: list[str]) -> int:
        return _door.run(command, cwd=root, env=env, check=False).returncode

    return synced(sync, root=root, prefix=prefix, run=run)


if __name__ == '__main__':
    raise SystemExit(main())

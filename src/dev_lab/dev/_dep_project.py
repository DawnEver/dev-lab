"""Target project declarations and commands for the dependency door."""

import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons import extras
from lab_commons.log import emit

from dev_lab.dev import uvrelease
from dev_lab.dev._dep_network import CHILD_WALL_S, run_change
from dev_lab.dev.family import declared_table
from dev_lab.dev.lockcheck import (
    TOOLCHAIN,
    UV_PIN,
    newest_stable,
    newest_uv,
    pin_stable,
    pin_uv,
    unreasoned_holds,
    uv_due,
    uv_version,
)
from dev_lab.dev.uvfollow import follow
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import current

#: The package every family kit builds on: a kit moved without it imports modules its floor does not carry (#994).
FAMILY_FLOOR: Final = 'lab-commons'
_FAMILY_SUFFIX: Final = '-lab'


def with_family_floor(packages: set[str]) -> set[str]:
    """*packages* plus :data:`FAMILY_FLOOR` when any of them is a family kit (``*-lab``); else unchanged."""
    if any(name.endswith(_FAMILY_SUFFIX) for name in packages):
        return {*packages, FAMILY_FLOOR}
    return set(packages)


def _checkout(cwd: Path, git_binary: str) -> tuple[Path, Path] | None:
    result = _door.run(
        [git_binary, '-C', str(cwd), 'rev-parse', '--show-toplevel', '--git-common-dir'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=30,
    )
    if result.returncode:
        return None
    lines = result.stdout.splitlines()
    common = Path(lines[1])
    return Path(lines[0]).resolve(), (cwd / common).resolve()


def target_root(root: Path | None, cwd: Path) -> Path:
    """A primary checkout's environment may move only from that checkout."""
    git_binary = shutil.which('git')
    if git_binary is None:
        msg = 'git is required to identify the target worktree safely'
        raise FileNotFoundError(msg)
    current = _checkout(cwd, git_binary)
    target = (cwd / root).resolve() if root is not None else current[0] if current else cwd.resolve()
    checkout = _checkout(target, git_binary)
    if checkout is not None and target == checkout[1].parent and (current is None or current[0] != target):
        if current is not None and current[1] == checkout[1]:
            msg = f'a worktree may not mutate main at {target}; bootstrap its own environment'
        else:
            msg = (
                f"{target} is another primary checkout, and a primary checkout's environment moves only from that "
                f'checkout: cd {target} && {sys.executable} -m dev_lab.dev.dep --bootstrap {target}'
            )
        raise ValueError(msg)
    return target


def target_or_refused(root: Path | None, cwd: Path | None) -> Path | None:
    """:func:`target_root` (*cwd* defaulting to the process's), or ``None`` once refused as ONE ``REFUSED:`` line."""
    try:
        return target_root(root, cwd or Path.cwd())
    except ValueError as exc:
        emit(f'REFUSED: {exc}')
        return None


class OtherUvRefused(RuntimeError):
    """The uv on PATH is not the one :func:`~dev_lab.dev.lockcheck.uv_version` pins, and this would write a lock."""


def parse_uv_version(said: str) -> str:
    """The version word of ``uv --version`` (``uv 0.13.5 (...)``); empty when uv said nothing parseable."""
    words = said.split()
    return words[1] if len(words) > 1 and words[0] == 'uv' else ''


def installed_uv_version(uv: str) -> str:
    """What the *uv* binary says it is."""
    done = _door.run([uv, '--version'], capture_output=True, text=True, encoding='utf-8', check=False, timeout=60)
    return parse_uv_version(done.stdout) if done.returncode == 0 else ''


def uv_remedy(version: str) -> str:
    """How a host gets uv *version*."""
    return f'make the uv {version} release reachable (dev_lab.dev.uvrelease installs it beside the PATH uv) and rerun'


def pin_file(root: Path) -> Path:
    """The uv pin a lock under *root* is written by: *root*'s own (a dev-lab checkout), else this kit's."""
    own = root / UV_PIN
    return own if own.is_file() else Path(__file__).with_name('uv.toml')


def lock_writer(uv: str, required: str, pin: Path) -> str:
    """The uv of exactly *required* that writes every lock: *uv* when it is that version, else that release's own.

    Never by moving the host's ``PATH`` uv (:mod:`dev_lab.dev.uvrelease`): two pins in flight on one host used to
    flip it back and forth. A uv that cannot be had is refused with why and the door: a lock written by another uv
    churns its revision line.
    """
    try:
        return uvrelease.writer(uvrelease.release(pin, required), uv, version_of=installed_uv_version)
    except (OSError, ValueError, KeyError) as why:
        msg = (
            f'every lock is written by uv {required} ({UV_PIN}), and that uv could not be had beside {uv}: {why}. '
            f'Retry `{sys.executable} -m dev_lab.dev.dep --lock-upgrade <root>` once the release is reachable'
        )
        raise OtherUvRefused(msg) from why


class ForeignEnvRefused(ValueError):
    """A sync or relock would run under an interpreter outside the target checkout's own environment."""


def own_interpreter(root: Path, python: str) -> str:
    """*python* when it is a file inside *root*'s own ``.venvs/``/``.venv``; else refuse naming both and the door.

    SYNC-OWNS-ITS-ENV (2026-11-17): ``forge sync`` in a checkout with no venv fell back to the interpreter that
    invoked it -- another checkout's venv -- and ran ``uv sync --python <that>``. A sync may strip or replace an
    unrelated environment without a word, so the only interpreter a sync or relock runs under is the target's own.
    """
    candidate = Path(python) if Path(python).is_file() else Path(sys.executable)
    resolved = candidate.absolute()
    owned = tuple(base / name for base in {root.absolute(), root.resolve()} for name in ('.venvs', '.venv'))
    if Path(python).is_file() and any(resolved.is_relative_to(home) for home in owned):
        if env_fits(root, python):
            return python
        msg = (
            f'ENV-FITS-ITS-PROJECT: the environment of {python} runs Python '
            f'{".".join(map(str, env_version(python) or ()))}, which {root} refuses (requires-python '
            f'{requires_python(root)}); a sync or relock under it fails at uv. Rebuild it on a fitting interpreter '
            f'first:\n{sys.executable} -m dev_lab.dev.dep --bootstrap {root}'
        )
        raise UnfitEnvRefused(msg)
    msg = (
        f'SYNC-OWNS-ITS-ENV: the interpreter {candidate} is not inside the own .venvs/ or .venv of the checkout '
        f'{root}, and a sync never runs under a foreign environment.\n'
        f'{sys.executable} -m dev_lab.dev.dep --bootstrap {root}'
    )
    raise ForeignEnvRefused(msg)


class UnfitEnvRefused(ValueError):
    """A sync or relock would run under the checkout's own environment, built on an interpreter it refuses."""


def requires_python(root: Path) -> str:
    """*root*'s ``[project] requires-python``; ``''`` where it declares none (or has no manifest)."""
    manifest = root / 'pyproject.toml'
    data = tomllib.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    declared: dict[str, Any] = data.get('project', {})
    return str(declared.get('requires-python') or '')


def env_version(python: str) -> tuple[int, ...] | None:
    """The Python release the environment of *python* was built on, from its ``pyvenv.cfg``; ``None`` unread."""
    cfg = Path(python).parent.parent / 'pyvenv.cfg'
    lines = cfg.read_text(encoding='utf-8', errors='replace').splitlines() if cfg.is_file() else []
    for key, _, value in (line.partition('=') for line in lines):
        if key.strip() in {'version_info', 'version'} and (release := re.findall(r'\d+', value)[:3]):
            return tuple(int(part) for part in release)
    return None


def env_fits(root: Path, python: str) -> bool:
    """Whether the environment of *python* fits *root*'s ``requires-python`` (an unread version is not refused)."""
    spec, version = requires_python(root), env_version(python)
    return not spec or version is None or release_fits(version, spec)


def bootstrap_python(root: Path, *, running: tuple[int, ...] = tuple(sys.version_info[:3]), uv: str = 'uv') -> str:
    """The interpreter a first environment of *root* is built with: the caller when it fits, else an installed fit.

    MEASURED 2026-11-24: a repo requiring 3.13 was bootstrapped from a 3.12 caller and ``uv sync --python
    <caller>`` refused it; MEASURED 2026-11-30 (v1 #442): a 3.13.15 caller met a ``==3.14.*`` target. The TARGET
    declares what it runs on: a caller fitting its ``requires-python`` (or a repo declaring none) builds under the
    caller; otherwise the interpreter uv finds installed for that spec (:func:`fetch_python` fetched one first where
    the host had none) -- a concrete path, never the caller. With none installed it refuses naming both versions.
    """
    spec = requires_python(root)
    if not spec or release_fits(running, spec):
        return sys.executable
    if found := installed_python(uv, spec):
        return found
    have = '.'.join(map(str, running))
    msg = (
        f'NO-FITTING-PYTHON: the caller runs Python {have}, but {root} declares requires-python {spec}, and uv '
        f'finds no installed interpreter fitting it. Install one, then rerun the bootstrap:\n'
        f'{sys.executable} -m dev_lab.dev.netverb -- {uv} python install "{spec}"'
    )
    raise NoFittingPythonRefused(msg)


class NoFittingPythonRefused(ValueError):
    """A bootstrap needs an interpreter fitting the target's ``requires-python`` and none is installed."""


#: Every refusal of this module the dependency door says and exits on (:mod:`dev_lab.dev.dep`).
REFUSALS = (OtherUvRefused, ForeignEnvRefused, UnfitEnvRefused, NoFittingPythonRefused)


def fetch_python(root: Path, *, run: Callable[..., Any], environment: dict[str, str] | None) -> str:
    """Fetch an interpreter fitting *root*'s ``requires-python`` when uv finds none; ``''`` once one is there.

    MEASURED 2026-11-27 (the family Python moved to 3.14, dev-lab #1045): a host holding only 3.15 and 3.13 cannot
    build a family environment until uv installs 3.14. The fetch is a network verb, so it runs through the one retry
    door (:func:`~dev_lab.dev._dep_network.run_change`); a fetch that fails answers why, with the door to rerun.
    """
    spec, uv = requires_python(root), shutil.which('uv')
    if not spec or uv is None or installed_python(uv, spec):
        return ''
    emit(f'[dep] no interpreter on this host fits {root} (requires-python {spec}): uv fetches one')
    if run_change([uv, 'python', 'install', spec], run=run, timeout=CHILD_WALL_S, cwd=root, environment=environment):
        return (
            f'uv could not fetch a Python fitting {spec}, which {root} requires -- rerun the fetch once the network '
            f'answers: {sys.executable} -m dev_lab.dev.netverb -- {uv} python install "{spec}"'
        )
    return ''


def installed_python(uv: str, spec: str) -> str:
    """The path of an installed interpreter *uv* finds fitting *spec* (a local read, no download); ``''`` if none."""
    done = cast(
        'subprocess.CompletedProcess[str]',
        _door.run(
            [uv, 'python', 'find', '--no-python-downloads', spec],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=60,
        ),
    )
    return done.stdout.strip() if done.returncode == 0 else ''


#: One requires-python clause: an operator and a dotted release, optionally ``.*``.
_CLAUSE: Final = re.compile(r'^(>=|<=|==|!=|~=|>|<)\s*(\d+(?:\.\d+)*(?:\.\*)?)$')


def release_fits(version: tuple[int, ...], spec: str) -> bool:
    """Whether *version* satisfies every comma-separated PEP 440 clause of *spec* (release segments only)."""
    for clause in filter(None, (part.strip() for part in spec.split(','))):
        match = _CLAUSE.match(clause)
        if match is None:
            return False
        op, text = match.groups()
        bound = tuple(int(n) for n in text.removesuffix('.*').split('.'))
        have = version[: len(bound)] if text.endswith('.*') or op in {'==', '!='} else version
        ok = {
            '>=': have >= bound,
            '>': have > bound,
            '<=': have <= bound,
            '<': have < bound,
            '==': have == bound,
            '!=': have != bound,
            '~=': version >= bound and version[: len(bound) - 1] == bound[:-1],
        }[op]
        if not ok:
            return False
    return True


def follow_pin(uv: str, required: str) -> str:
    """Move the host's *uv* to *required* through its own installer; ``''`` once it is, else why it is not."""
    return follow(uv, required, version_of=installed_uv_version)


def uv_command(root: Path, python: str, selected: Sequence[str], *, frozen: bool = False) -> list[str]:
    """One target-addressed ``uv sync``: it installs exactly the committed ``uv.lock`` and never writes it.

    A *frozen* sync builds the lock without asking whether it still matches ``pyproject.toml`` -- a bootstrap, and
    the sync that follows a relock. Every other sync is ``--locked``: it refuses a lock that no longer matches
    (:func:`stale_lock_note` names the door), so ``dep --sync`` leaves ``uv.lock`` byte-identical (user ruling
    2026-11-27). The one writer of a lock is :func:`lock_upgrade_command`; a family kit moves through it.
    Only a frozen sync with no environment yet, or one built on an interpreter the target's ``requires-python``
    refuses -- a bootstrap -- builds under that requirement (:func:`bootstrap_python`); every other command
    runs under the checkout's own (:func:`own_interpreter`).
    """
    uv = shutil.which('uv')
    if uv is None:
        msg = 'bootstrap/sync requires uv on PATH'
        raise FileNotFoundError(msg)
    built = Path(python).is_file() and env_fits(root, python)
    interpreter = bootstrap_python(root, uv=uv) if frozen and not built else own_interpreter(root, python)
    command = [uv, 'sync', '--project', str(root), '--python', interpreter]
    command.append('--compile-bytecode')  # D24: the first hook after a relock never compiles its imports
    for extra in selected:
        command.extend(('--extra', extra))
    return [*command, '--frozen' if frozen else '--locked']


def lock_check_command(sync: Sequence[str]) -> list[str]:
    """``uv lock --check`` under the same uv, project and interpreter as the *sync* command: read-only."""
    at = list(sync).index('--project')
    return [sync[0], 'lock', '--check', *sync[at : at + 4]]


def stale_lock_note(root: Path) -> str:
    """Why a ``--locked`` sync of *root* was refused, and the door that relocks it."""
    return (
        f'REFUSED: {root / "uv.lock"} no longer matches {root / "pyproject.toml"}, and dep --sync installs the '
        f'committed lock and never writes it. Relock: {sys.executable} -m dev_lab.dev.dep --lock-upgrade {root} '
        '[--upgrade-package NAME], then commit uv.lock'
    )


def lock_upgrade_command(root: Path, python: str, required: str, packages: Sequence[str] = ()) -> list[str]:
    """``uv lock --upgrade`` for *root* by uv *required*: every requirement re-resolved to the newest it admits.

    Named *packages* move alone (``--upgrade-package``); everything else stays where the lock holds it.
    """
    uv = shutil.which('uv')
    if uv is None:
        msg = 'a lock upgrade requires uv on PATH'
        raise FileNotFoundError(msg)
    interpreter = own_interpreter(root, python)
    uv = lock_writer(uv, required, pin_file(root))
    moves = [part for package in sorted(with_family_floor(set(packages))) for part in ('--upgrade-package', package)]
    moves = moves or ['--upgrade']
    return [uv, 'lock', *moves, '--project', str(root), '--python', interpreter]


def anchor_paths(root: Path, anchors: object) -> tuple[Path, ...]:
    """Resolve only project-owned anchors, including symlink and drive-path refusals."""
    if not isinstance(anchors, (list, tuple)) or any(not isinstance(path, str) for path in anchors):
        msg = 'tool.dev_lab.anchors.paths must be an array of project-relative paths'
        raise ValueError(msg)
    paths = tuple((root / path).resolve() for path in anchors)
    if any(
        Path(path).is_absolute() or ':' in path or resolved == root or not resolved.is_relative_to(root)
        for path, resolved in zip(anchors, paths, strict=True)
    ):
        msg = 'dependency verdict anchors must stay inside the target project'
        raise ValueError(msg)
    return paths


def read_project(root: Path, requested: Sequence[str] | None) -> tuple[str, tuple[str, ...], tuple[Path, ...]]:
    """Validate target-owned environment, extras and anchors before mutation.

    The extras are the repo's declared ones (``[tool.dev_lab.dep] extras``) followed by every *requested* one: a
    named extra adds to the always-on set and never drops it.

    Anchors live in their own ``[tool.dev_lab.anchors] paths``: ``[tool.dev_lab.dep]`` is
    :mod:`lab_commons.extras`'s closed table, read by that one reader, which refuses any key it does not own.
    """
    manifest = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    available = manifest.get('project', {}).get('optional-dependencies', {})
    declared = extras.extras_for(manifest, (), str(root / 'pyproject.toml'))
    # A named extra ADDS to the always-on ones (dev-lab #1005): `--extra gpu` replacing `dev` left no dev_lab.
    selected = tuple(dict.fromkeys([*declared, *(requested or ())]))
    unknown = set(selected) - set(available)
    if unknown:
        msg = f'unknown dependency extras: {sorted(unknown)}'
        raise ValueError(msg)
    prefix = current(root)
    if not prefix.resolve().is_relative_to(root.resolve()):
        msg = (
            f'{root} must use its own environment, not the alias {prefix} -> {prefix.resolve()}; '
            f'door: python -m dev_lab.dev.dep --bootstrap {root}, then run the door from the interpreter of that tree'
        )
        raise ValueError(msg)
    python = str(prefix.joinpath(*VENV_LAYOUTS[os.name][1:]))
    return python, tuple(selected), anchor_paths(root, declared_table(manifest, 'anchors', {}).get('paths', ()))


def lock_upgrade(
    root: Path,
    python: str,
    *,
    run: Callable[..., Any],
    dry_run: bool,
    environment: dict[str, str],
    stable: Callable[[], str] = newest_stable,
    newest: Callable[[], str] = newest_uv,
    packages: Sequence[str] = (),
) -> int:
    """Rewrite *root*'s lock at the newest resolution -- the remedy :mod:`dev_lab.dev.lockcheck` names.

    The holds the forge refuses (famtests.lockpin) are refused HERE first, before anything resolves: a lock written
    under an unreasoned hold would only be refused again at the push. Only the lock -- and a pinned
    ``rust-toolchain.toml``, moved to *stable* (user ruling 2026-10-25), and a carried uv pin (dev-lab's
    :data:`~dev_lab.dev.lockcheck.UV_PIN`), moved to *newest* and written BY that uv (user directive 2026-11-05) --
    moves in this step; the
    environment then follows it through the seated frozen sync in :func:`dev_lab.dev.dep.main`. Named *packages*
    move ALONE (the relock's in-house scope, :mod:`dev_lab.dev.relock`): the toolchain and the uv pin are
    third-party and stay where they are.
    """
    holds = unreasoned_holds((root / 'pyproject.toml').read_text(encoding='utf-8'))
    if holds:
        emit('REFUSED: ' + '; '.join(f'{hold} holds a requirement below the newest with no reason' for hold in holds))
        return 1
    try:
        required = uv_due(root, newest()) if (root / UV_PIN).is_file() and not packages else uv_version(root)
        # Read BEFORE anything is written (#996): a toolchain that cannot be resolved refuses a run that moved nothing.
        toolchain = stable() if not packages and (root / TOOLCHAIN).is_file() else None
        command = lock_upgrade_command(root, python, required, packages)
    except (OtherUvRefused, ForeignEnvRefused, UnfitEnvRefused, OSError) as exc:
        emit(f'REFUSED: {exc}')
        return 1
    if dry_run:
        emit('would run: ' + ' '.join(command))
        return 0
    code = run_change(command, run=run, timeout=CHILD_WALL_S, cwd=root, environment=environment)
    if code == 0 and toolchain is not None:
        pin_stable(root, toolchain)
    if code == 0 and not packages and (root / UV_PIN).is_file():
        moved = uvrelease.release(pin_file(root), required)
        pin_uv(root, required, {key: digest for key, (_asset, digest) in moved.assets.items()})
    return code


def name_an_unfit_python(command: Sequence[str], root: Path, *, failed: bool) -> None:
    """After a failed sync: when its ``--python`` runs a Python *root*'s ``requires-python`` refuses, name the door.

    dev-lab #1253: ``uv sync`` failed as "incompatible with the project's Python requirement" and the report named
    no door. The door is a NEW environment built on a fitting interpreter (:func:`bootstrap_python`), and how to get
    one where the host has none.
    """
    if not failed or '--python' not in command:
        return
    python = command[list(command).index('--python') + 1]
    spec, version = requires_python(root), env_version(python) or _probed_version(python)
    if not spec or version is None or release_fits(version, spec):
        return
    emit(
        f'ENV-FITS-ITS-PROJECT: the sync ran on Python {".".join(map(str, version))} ({python}), which {root} '
        f'refuses (requires-python {spec}).\nDoor: build a new environment on a fitting interpreter: '
        f'{sys.executable} -m dev_lab.dev.dep --bootstrap {root} (where none is installed, first: '
        f'{sys.executable} -m dev_lab.dev.netverb -- uv python install "{spec}")'
    )


def _probed_version(python: str) -> tuple[int, ...] | None:
    """*python*'s release, asked of it; ``None`` when it does not answer."""
    try:
        done = _door.run(
            [python, '-c', 'import sys; print(*sys.version_info[:3])'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=60,
        )
    except OSError, subprocess.SubprocessError:
        return None
    parts = str(done.stdout).split()
    return tuple(int(part) for part in parts) if done.returncode == 0 and all(p.isdigit() for p in parts) else None


def name_a_stale_lock(
    command: Sequence[str], root: Path, *, failed: bool, run: Callable[..., Any], environment: dict[str, str]
) -> None:
    """After a failed ``--locked`` sync: when *root*'s lock no longer matches its manifest, name the relock door."""
    if not failed or '--locked' not in command:
        return
    check = lock_check_command(command)
    if run_change(check, run=run, timeout=CHILD_WALL_S, cwd=root, environment=environment):
        emit(stale_lock_note(root))

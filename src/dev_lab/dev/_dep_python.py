"""The Python a dependency-door target runs on: its ``requires-python``, the interpreter that fits it, and the door.

Split from :mod:`dev_lab.dev._dep_project` along its seam: that module builds the project's commands, this one
answers which interpreter they may run under.
"""

import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev._dep_network import CHILD_WALL_S, run_change


def requires_python(root: Path) -> str:
    """*root*'s ``[project] requires-python``; ``''`` where it declares none (or has no manifest)."""
    manifest = root / 'pyproject.toml'
    data = tomllib.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    declared: dict[str, Any] = data.get('project', {})
    return str(declared.get('requires-python') or '')


_RELEASE: Final = re.compile(r'(?<![\d.])(\d+)\.(\d+)(?:\.(\d+))?')


def pinned_release(pin: str) -> tuple[int, ...] | None:
    """The release a ``UV_PYTHON`` request names (``3.13``, ``cpython@3.13.1``, ``python3.13``); ``None`` when none."""
    found = _RELEASE.search(pin)
    return tuple(int(part) for part in found.groups() if part is not None) if found else None


#: The rule a child uv's interpreter request answers to: the repo's declaration, never an inherited pin.
DECLARED_RULE: Final = 'INTERPRETER-IS-DECLARED'
_UV_PYTHON: Final = 'UV_PYTHON'


def declared_env(root: Path, base: Mapping[str, str]) -> dict[str, str]:
    """*base* with ``UV_PYTHON`` set to *root*'s ``requires-python``; *base* unchanged where *root* declares none.

    Consumer #1934: a user-wide ``UV_PYTHON=3.13`` made every child uv of a repo pinned to 3.14 (the family Python,
    :data:`dev_lab.dev.pythontoolchain.VERSION`, rendered as ``requires-python``) select 3.13. The child gets the
    declaration, so an ambient value never selects; one the declaration refuses is named, and the user's environment
    is left as it is.
    """
    spec = requires_python(root)
    if not spec:
        return dict(base)
    ambient = base.get(_UV_PYTHON, '').strip()
    if (release := pinned_release(ambient)) is not None and not release_fits(release, spec):
        emit(
            f'{DECLARED_RULE}: the inherited UV_PYTHON={ambient} contradicts {root} requires-python {spec}; this '
            f'child uv runs UV_PYTHON={spec} (the declaration) instead, and the user environment is unchanged.\n'
            'Door: remove UV_PYTHON from the user environment, or, if this seat intends it, declare [dev] '
            f'uv_python = "{ambient}" in the hosts-config file of this host and re-render the machine file',
            err=True,
        )
    return {**base, _UV_PYTHON: spec}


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

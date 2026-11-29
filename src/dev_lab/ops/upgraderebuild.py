"""REBUILD ON THE FAMILY PYTHON: ``upgrade`` moves ``[ops] python``'s venv onto the interpreter its target requires.

MEASURED 2026-11-29: a forge host's ``[ops] python`` was a venv on the system Python 3.12 when dev-lab moved to the
family Python 3.14 (``requires-python >=3.14,<3.15``), so every install into it failed at resolution and the follow
timer failed with nobody alerted. The TARGET commit declares what it runs on -- the ``requires-python`` of its own
``uv.lock`` (the resolver's copy of its pyproject's, the very constraint that refused), already fetched with the
lock -- so when ``[ops] python`` does not satisfy it (:func:`unmet`), the upgrade (:func:`rebuild`):

1. installs a satisfying interpreter with uv into ``[ops.upgrade] python_dir`` (uv-managed, world-readable);
2. moves the venv ASIDE -- a venv's scripts embed their own path, so it is never built elsewhere and renamed;
3. builds the venv AT THE SAME PATH on that interpreter, so ``[ops] python`` and every unit keep working;
4. runs the upgrade's own install and self-checks; on any failure it removes the new venv and restores the old one.

A satisfied interpreter, or one whose version or spec is unread, changes nothing: the upgrade runs as before.
"""

from __future__ import annotations

import re
import shutil
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from dev_lab.dev.githooks.fitting import fits
from dev_lab.ops.config import OpsConfig

__all__ = ['VERSION_PROBE', 'bootstrap_door', 'mismatch', 'rebuild', 'requires', 'unmet']

#: Prints the release of the interpreter running it (``3.12.3``).
VERSION_PROBE: Final = 'import sys; print(*sys.version_info[:3], sep=".")'

#: uv's resolution refusal when an environment's Python misses the target's ``requires-python``.
_REFUSAL: Final = re.compile(
    r'current Python version \((?P<version>[\d.]+)\) does not satisfy '
    r'Python(?P<spec>[<>=!~][^\s,]*(?:,\s*[<>=!~][^\s,]*)*)'
)
_RELEASE: Final = re.compile(r'\d+(?:\.\d+)*')

#: Runs a command line; its exit code and output.
type Runner = Callable[[Sequence[str]], tuple[int, str]]


def requires(lock: str) -> str:
    """The ``requires-python`` the target's *lock* records; ``''`` when it records none."""
    return str(tomllib.loads(lock).get('requires-python') or '')


def unmet(config: OpsConfig, lock: str, probe: Runner) -> str:
    """The target's ``requires-python`` when ``[ops] python`` does not satisfy it; ``''`` when it does or is unread."""
    spec = requires(lock)
    if not spec:
        return ''
    code, said = probe([config.python, '-c', VERSION_PROBE])
    version = said.strip()
    if code != 0 or not _RELEASE.fullmatch(version):
        return ''
    return '' if fits(version, spec) else spec


def mismatch(said: str) -> tuple[str, str] | None:
    """``(version, spec)`` when *said* is uv refusing an interpreter for the target's ``requires-python``."""
    found = _REFUSAL.search(said)
    return (found['version'], found['spec']) if found else None


def bootstrap_door(source: str, ref: str, config_path: str, spec: str) -> str:
    """The one-time door for a host whose installed dev-lab predates :func:`rebuild`: run THIS upgrade once.

    It runs the target's own ``upgrade`` from a throwaway environment on a fitting interpreter; that upgrade rebuilds
    ``[ops] python`` in place, and every later upgrade (the follow timer's too) rebuilds by itself.
    """
    return (
        f'sudo uv run --no-project --python "{spec}" --with "dev-lab[ops] @ git+{source}@{ref}" -- '
        f'python -m dev_lab.ops --config {config_path} upgrade'
    )


def _move(source: Path, target: Path) -> None:
    source.replace(target)


def _remove(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def rebuild(
    config: OpsConfig,
    spec: str,
    *,
    run: Runner,
    onto: Callable[[], tuple[int, str]],
    move: Callable[[Path, Path], None] | None = None,
    remove: Callable[[Path], None] | None = None,
) -> tuple[int, str]:
    """Rebuild ``[ops] python``'s venv in place on a Python fitting *spec*, then *onto* (install + self-checks).

    Any failure after the venv moved aside removes the new one and restores the old; the exit code and what happened.
    """
    role = config.upgrade
    if role is None:
        msg = f'{config.path} enables no [ops.upgrade]'
        raise ValueError(msg)
    move, remove = move or _move, remove or _remove
    uv = role.uv or shutil.which('uv') or 'uv'
    managed = ['env', f'UV_PYTHON_INSTALL_DIR={role.python_dir}', uv]
    venv = Path(config.python).parent.parent
    aside = venv.with_name(f'{venv.name}.before-rebuild')
    if aside.exists():
        return 2, f'refused: {aside} exists (an earlier rebuild left it): restore or remove it, then upgrade again'
    code, said = run([*managed, 'python', 'install', spec])
    if code != 0:
        return code, f'uv could not install a Python fitting {spec} into {role.python_dir}: {said.strip()}'
    move(venv, aside)
    code, said = run([*managed, 'venv', '--managed-python', '--python', spec, str(venv)])
    if code == 0:
        code, said = onto()
    if code == 0:
        remove(aside)
        return 0, f'{said.strip()}; [ops] python rebuilt in place on a Python fitting {spec} ({role.python_dir})'
    remove(venv)
    move(aside, venv)
    return code, f'{said.strip()}; the rebuild onto a Python fitting {spec} FAILED: the old venv is restored'

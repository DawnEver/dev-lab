"""LOCK PINS: an environment whose git-installed packages differ from the checkout's ``uv.lock`` is STALE.

THE RULE (PIN + FRESHNESS, user ruling 2026-10-17). Every install is ``uv sync --frozen`` from the
commit's own lock, so a commit's code and its exact dependencies are tested together; freshness of the
lock itself is the forge's (:mod:`dev_lab.dev.relock`, :mod:`dev_lab.dev.forgeheadgate`), its PIN
:mod:`dev_lab.dev.famtests.lockpin`'s. A run asks one question: does this interpreter hold what the
checkout's ``uv.lock`` pins? Never where a dependency's
branch tip has moved since -- a commit locked before its dependency moved is still its own exact pair.

THE CHECK, local by construction. Every installed distribution with a git origin carries its commit in
``direct_url.json`` (PEP 610); the lock carries the commit after ``#`` in its ``source = { git = ... }``.
A distribution the lock does not pin by git is not judged here. No network, so no third answer.
"""

from __future__ import annotations

import json
import sys
import tomllib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.family import declared_table
from dev_lab.dev.venvpath import current_os_name, remedy_interpreter, running_interpreter
from dev_lab.dev.venvpointer import POINTER

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

__all__ = [
    'Installed',
    'installed_git',
    'lock_freshness',
    'locked_git',
    'mismatches',
    'pinned_git',
    'refusal',
    'sync_door',
]

_DOOR_KEY: Final = 'ENV-MUTATION-THROUGH-THE-DOOR'


@dataclass(frozen=True, slots=True)
class Installed:
    """One distribution installed from git: its canonical name and the commit that landed."""

    name: str
    commit: str


def _canonical(name: str) -> str:
    return name.lower().replace('_', '-')


def installed_git(
    distributions: Callable[[], Iterable[metadata.Distribution]] = metadata.distributions,
) -> tuple[Installed, ...]:
    """Every distribution in THIS interpreter installed from a git URL (PEP 610)."""
    found: dict[str, Installed] = {}
    for distribution in distributions():
        name = _canonical(distribution.metadata['Name'] or '')
        try:
            origin = json.loads(distribution.read_text('direct_url.json') or '{}')
        except ValueError:
            continue
        vcs = origin.get('vcs_info', {})
        if vcs.get('vcs') == 'git' and vcs.get('commit_id'):
            found[name] = Installed(name, vcs['commit_id'])
    return tuple(found[name] for name in sorted(found))


def locked_git(lock: Path) -> dict[str, str]:
    """Package name -> the commit *lock* pins it at, for every package the lock sources from git."""
    return pinned_git(lock.read_text(encoding='utf-8')) if lock.is_file() else {}


def pinned_git(lock: str) -> dict[str, str]:
    """:func:`locked_git` of lock TEXT -- a lock read at a commit rather than off the disk."""
    pins: dict[str, str] = {}
    for package in tomllib.loads(lock).get('package', []):
        git = package.get('source', {}).get('git')
        if isinstance(git, str) and '#' in git:
            pins[_canonical(package['name'])] = git.rpartition('#')[2]
    return pins


def mismatches(installed: Iterable[Installed], pins: Mapping[str, str]) -> tuple[tuple[Installed, str], ...]:
    """Each installed git distribution whose commit is not the one the lock pins, with the pinned commit."""
    return tuple((one, pins[one.name]) for one in installed if one.name in pins and pins[one.name] != one.commit)


def sync_door(root: Path) -> str:
    """The command *root* offers for a dependency change: ``[tool.dev_lab.doors]``, else the shared one, on *root*.

    The shared one is RUNNABLE AS PRINTED (2026-11-30: ``<venv python> -m dev_lab.dev.dep --bootstrap`` named no
    interpreter): this interpreter, which carries dev_lab, and the checkout ``--bootstrap`` requires.
    """
    manifest = root / 'pyproject.toml'
    if manifest.is_file():
        doors = declared_table(tomllib.loads(manifest.read_text(encoding='utf-8')), 'doors', {})
        door = doors.get(_DOOR_KEY)
        if isinstance(door, str) and door:
            return door
    return f'{running_interpreter()} -m dev_lab.dev.dep --bootstrap {root.as_posix()}'


def lagging(rows: Iterable[tuple[Installed, str]]) -> str:
    """Each package that differs from the lock: what is installed, what the lock pins."""
    return '; '.join(f'{one.name} installed {one.commit[:12]}, uv.lock pins {pin[:12]}' for one, pin in rows)


def refusal(stale: Iterable[tuple[Installed, str]], *, door: str) -> str | None:
    """The refusal naming every package that differs from the lock and the remedy; ``None`` when none does."""
    rows = tuple(stale)
    if not rows:
        return None
    return (
        f'the environment is STALE -- {lagging(rows)}. A run here would judge this commit against dependencies its '
        f"lock does not pin. Remedy: {door} (a frozen sync from the checkout's uv.lock), then re-run."
    )


#: A copy, inside a venv's prefix, of the lock that venv was installed from when that is not its checkout's: CI's
#: review door writes it, being the BASE's kit by design (dev-lab #1633: a relock PR's head lock refused the door that
#: judges it, every time). In the prefix, not the environment, so no other interpreter in the job inherits it.
INSTALLED_FROM: Final = 'installed-from.uv.lock'


def lock_freshness(root: Path, *, prefix: Path | None = None) -> str | None:
    """The refusal for THIS interpreter against ``root/uv.lock``; ``None`` when it holds what the lock pins.

    An interpreter carrying the lock it was installed from (:data:`INSTALLED_FROM`) is judged against THAT lock.

    A FOREIGN interpreter (its *prefix*, default ``sys.prefix``, is not ``root/.venv``) is told the checkout's own
    interpreter: ``--bootstrap root`` rebuilds root's venv, never the running one, so naming it alone left STALE
    standing after every bootstrap (2026-12-02, verify run by the kit's interpreter on a consumer worktree).
    """
    door = sync_door(root)
    running = Path(prefix if prefix is not None else sys.prefix).absolute()
    if running.resolve() != (root / POINTER).absolute().resolve():
        own = remedy_interpreter(root, os_name=current_os_name())
        door = (
            f"re-run with this checkout's own interpreter {own} -- the running one ({running.as_posix()}) is not "
            f"this checkout's venv, so a bootstrap of {root.as_posix()} cannot change it; if {own} is missing or "
            f'stale too, first {door}'
        )
    return refusal(behind(root, prefix=prefix), door=door)


def behind(root: Path, *, prefix: Path | None = None) -> list[tuple[Installed, str]]:
    """The git deps of this interpreter that differ from ``root/uv.lock`` (or its :data:`INSTALLED_FROM`)."""
    running = Path(prefix if prefix is not None else sys.prefix).absolute()
    lock = own if (own := running / INSTALLED_FROM).is_file() else root / 'uv.lock'
    return list(mismatches(installed_git(), locked_git(lock)))

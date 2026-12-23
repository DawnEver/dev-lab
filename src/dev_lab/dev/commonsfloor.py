"""COMMONS-BELOW-FLOOR: a kit whose lab-commons lacks a module dev-lab imports is refused by name, with its heal.

THE INCIDENT (2026-11-20). dev-lab 5e4e0334 imports ``lab_commons.storage`` at load. A consumer relocked dev-lab
alone (``--upgrade-package dev-lab``) while dev-lab's declared floor on lab-commons predated that module, so the lock
kept an older lab-commons and the frozen sync built a kit whose own dependency door died on a bare ``ImportError``
-- the one door that relocks lab-commons could not run to heal it.

TWO HALVES. The CAUSE is closed in ``pyproject.toml``: dev-lab's lab-commons floor names the first lab-commons
carrying every module it imports, so a lock that moves dev-lab must move lab-commons with it. THIS module is the
WALL for a kit that is already mismatched: :func:`importing` turns the missing ``lab_commons`` submodule into
:class:`CommonsBelowFloor`, whose message names the heal -- the same door run from ANY healthy dev-lab interpreter
(another checkout's), which relocks lab-commons into this checkout's own environment.

A STALE VENV IS A THIRD CASE (2026-11-22). A ``git pull`` moves a checkout's code and lock ahead of its venv: the
lock already carries the lab-commons the code needs, the venv still holds the older one, and ``from lab_commons
import extras`` dies as a bare ``ImportError: cannot import name``. Relocking is not the door there -- the lock is
right; a sync of the checkout is. :func:`importing` tells the two apart by comparing the installed
lab-commons with the one the checkout's ``uv.lock`` pins, and ``entry=True`` (a ``python -m`` entry point) turns
the refusal into its message on stderr and exit 2 instead of a traceback.

THE DOOR IS RUN BY ANOTHER INTERPRETER (2026-11-26). This kit's own ``dep --sync`` is refused by this very wall,
and a raw ``uv sync`` by NETWORK-VERB, so a door spelled either way is a wall with no door. Exempting ``dep --sync``
from the floor is not possible here: the floor IS the import failure of the lab-commons modules ``dep`` loads. So
both doors name ``dep`` run by :func:`healthy_interpreter` -- the first interpreter of a sibling checkout (the
repository's worktrees, the main one first) whose ``dev_lab.dev.dep`` imports -- with ``--root`` aimed at THIS
checkout (SYNC-OWNS-ITS-ENV admits the foreign invoker). Derived, never a hard-coded path.

A FAMILY FILE NEWER THAN THE KIT IS A FOURTH (2026-11-30). Every module imports, but the installed lab-commons
reads the shared family file with an older schema (``[storage] runs is not a storage key; allowed: ['remotes']``),
so ``dep --bootstrap`` died on a traceback deep in a seat claim. :func:`schema_refusal` names the cause (the
installed and locked lab-commons, lab-commons' own words) and the door: the same bootstrap run by a sibling
interpreter that both imports ``dep`` AND reads the family file (:func:`_reads_family`).

AN OVERLAY WHOSE LENDER IS GONE IS A FIFTH (live 2026-12-17). An overlay borrows another worktree's environment
(:mod:`dev_lab.dev.venvshare`); its lender's tree was removed, and ``verify`` died on a bare ``No module named
'lab_commons'`` -- nothing is below a floor, every borrowed package is gone at once. :func:`lender_gone` names the
missing lender and the door, a fresh bootstrap of this checkout (it borrows a living environment or builds its own).

IMPORTS ONLY THE STANDARD LIBRARY and the dependency-free :mod:`dev_lab.dev.venvpointer`, so it loads against any
lab-commons.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from importlib import metadata
from pathlib import Path

from dev_lab.dev.venvpointer import BORROWED, env_checkout

__all__ = [
    'CommonsBelowFloor',
    'family_unreadable',
    'floor_exit',
    'heal',
    'healthy_interpreter',
    'importing',
    'lender_gone',
    'locked_commons',
    'schema_refusal',
    'sync_door',
]

RULE = 'COMMONS-BELOW-FLOOR'
#: What a door names when no sibling interpreter passes the floor: the need, not a wrong path.
ANY_HEALTHY = '<a dev-lab python whose lab-commons passes the floor>'
_VENV_PYTHON = ('Scripts', 'python.exe') if os.name == 'nt' else ('bin', 'python')


class CommonsBelowFloor(ImportError):
    """A kit's lab-commons lacks a module this dev-lab imports; the message names the heal."""


def _sibling_interpreters(checkout: Path) -> list[Path]:
    """Every venv interpreter of *checkout*'s repository, the main worktree first (``git worktree list``)."""
    git = shutil.which('git')
    if git is None:
        return []
    try:
        listed = subprocess.run(
            [git, '-C', str(checkout), 'worktree', 'list', '--porcelain'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=30,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return []
    trees = [Path(line.removeprefix('worktree ')) for line in listed.splitlines() if line.startswith('worktree ')]
    return [found for tree in trees if (found := tree.joinpath('.venv', *_VENV_PYTHON)).is_file()]


def _passes_floor(python: Path) -> bool:
    """*python* can run the door: its ``dev_lab.dev.dep`` imports (in its own environment)."""
    try:  # -I: isolated, so an inherited PYTHONPATH cannot lend it this kit's (or a planted) lab-commons
        ran = subprocess.run(
            [str(python), '-I', '-c', 'import dev_lab.dev.dep'], capture_output=True, check=False, timeout=60
        )
    except OSError, subprocess.SubprocessError:
        return False
    return ran.returncode == 0


#: The probe :func:`_reads_family` runs: the door imports AND its lab-commons reads the family file's schema.
_READS_FAMILY = 'import dev_lab.dev.dep; from lab_commons import storage; storage.declared()'


def _reads_family(python: Path) -> bool:
    """*python* can run the door against THIS family file: :func:`_passes_floor` and its storage schema reads it."""
    try:
        ran = subprocess.run([str(python), '-I', '-c', _READS_FAMILY], capture_output=True, check=False, timeout=60)
    except OSError, subprocess.SubprocessError:
        return False
    return ran.returncode == 0


def healthy_interpreter(
    candidates: Iterable[Path], *, passes: Callable[[Path], bool] = _passes_floor, own: Path | None = None
) -> str:
    """The first candidate other than *own* that *passes* the floor, else :data:`ANY_HEALTHY`."""
    own_resolved = own.resolve() if own else None
    for python in candidates:
        if python.resolve() != own_resolved and passes(python):
            return str(python)
    return ANY_HEALTHY


def _door_python(root: Path) -> str:
    return healthy_interpreter(_sibling_interpreters(root), own=Path(sys.executable))


def heal(root: Path) -> str:
    """The command that relocks lab-commons into *root*'s own environment, run from a healthy dev-lab kit."""
    return f'{_door_python(root)} -m dev_lab.dev.dep --lock-upgrade {root} --upgrade-package lab-commons'


def sync_door(root: Path) -> str:
    """The command that syncs *root*'s venv to its (already right) lock, run from a healthy dev-lab kit."""
    return f'{_door_python(root)} -m dev_lab.dev.dep --root {root} --sync'


def family_unreadable(error: BaseException) -> bool:
    """*error* is lab-commons refusing the family file (its ``StorageError``), named without importing lab-commons."""
    return type(error).__module__ == 'lab_commons.storage' and type(error).__name__ == 'StorageError'


def schema_refusal(error: Exception, root: Path) -> str:
    """The refusal for a kit whose lab-commons cannot read the family file: the cause, then the runnable door."""
    checkout = _own_checkout()
    locked = locked_commons(checkout) if checkout else None
    pins = f'; its uv.lock pins {locked}' if locked and locked != _installed_commons() else ''
    python = healthy_interpreter(_sibling_interpreters(root), passes=_reads_family, own=Path(sys.executable))
    return (
        f'{RULE}: this kit ({sys.executable}) holds lab_commons {_installed_commons()}, which predates the family '
        f"file's schema ({error}){pins}. Bootstrap from an interpreter whose lab-commons reads it:\n"
        f'{python} -m dev_lab.dev.dep --bootstrap {root}'
    )


def refused(
    error: Exception, root: Path, known: tuple[type[Exception], ...], *, say: Callable[[str], None]
) -> int | None:
    """Say the refusal for *error* and return its exit code; ``None`` when it is no refusal.

    A *known* refusal exits 1, a kit whose lab-commons cannot read the family file exits 2; anything else is a
    defect the caller re-raises, never dressed as a refusal.
    """
    if isinstance(error, known):
        say(f'REFUSED: {error}')
        return 1
    if family_unreadable(error):
        say(f'REFUSED: {schema_refusal(error, root)}')
        return 2
    return None


def locked_commons(checkout: Path) -> str | None:
    """The lab-commons version *checkout*'s ``uv.lock`` pins, or ``None`` when it has no readable lock or pin."""
    try:
        lock = tomllib.loads((checkout / 'uv.lock').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return None
    return next((str(row.get('version')) for row in lock.get('package', []) if row.get('name') == 'lab-commons'), None)


def _installed_commons() -> str | None:
    try:
        return metadata.version('lab-commons')
    except metadata.PackageNotFoundError:
        return None


def _own_checkout() -> Path | None:
    """The source checkout this dev-lab runs from (editable install), else ``None`` (a built kit has no lock)."""
    return next((up for up in Path(__file__).resolve().parents if (up / 'uv.lock').is_file()), None)


def lender_gone(prefix: Path) -> str:
    """The wall for an overlay at *prefix* whose borrowed environment is gone (module docstring); ``''`` otherwise."""
    try:
        lent = Path((prefix / BORROWED).read_text(encoding='utf-8').strip())
    except OSError:
        return ''
    if lent.is_dir():
        return ''
    checkout = env_checkout(prefix) or prefix
    return (
        f'{RULE}: {prefix} is an overlay borrowing {lent}, which is gone (its worktree removed or that environment '
        f'reclaimed), so every package it lent -- lab_commons first -- is missing. Bootstrap this checkout again (it '
        f'borrows a living environment or builds its own), then run this again:\n'
        f'{_door_python(checkout)} -m dev_lab.dev.dep --bootstrap {checkout}'
    )


def _refusal(name: str, root: Path | None) -> str:
    if gone := lender_gone(Path(sys.prefix)):
        return gone
    checkout, installed = _own_checkout(), _installed_commons()
    locked = locked_commons(checkout) if checkout else None
    if checkout is not None and locked and installed != locked:
        return (
            f"{RULE}: {checkout}'s venv holds lab_commons {installed}, older than its code needs ({name} missing; "
            f'its uv.lock pins {locked}). Sync it from another interpreter, then run this again:\n{sync_door(checkout)}'
        )
    return (
        f'{RULE}: this kit ({sys.executable}) has a lab-commons without {name}, which this dev-lab imports: its '
        f"lock moved dev-lab without lab-commons. Heal it from another checkout's dev-lab interpreter:\n"
        f'{heal(root or Path.cwd())}'
    )


def floor_exit(
    missing: ImportError, root: Path | None, rescue: Callable[[str], int | None] | None = None
) -> int | None:
    """The exit code for *missing* at an entry point, or ``None`` when it does not name lab_commons (a defect).

    *rescue* (``dep``'s :func:`dev_lab.dev._dep_rescue.rescue`) heals it and answers its own code; when it is
    absent or does not serve this run, the refusal goes to stderr and the code is 2. ONE reading of the failure for
    an import at load (:func:`importing`) and one made inside a function, past it (``dep``'s ``main``).
    """
    if (what := _missing(missing)) is None:
        return None
    if rescue is not None and (code := rescue(what)) is not None:
        return code
    # lab_commons (and so its emit) is what is below the floor here: the bytes go to fd 2 in UTF-8, chosen here
    os.write(2, f'{_refusal(what, root)}\n'.encode())
    return 2


def _missing(missing: ImportError) -> str | None:
    """What of lab_commons *missing* reports absent -- the module, or the name with its message -- else ``None``."""
    name = missing.name or ''
    if name != 'lab_commons' and not name.startswith('lab_commons.'):
        return None
    return name if isinstance(missing, ModuleNotFoundError) else f'{name} ({missing})'


@contextmanager
def importing(
    root: Path | None = None, *, entry: bool = False, rescue: Callable[[str], int | None] | None = None
) -> Generator[None]:
    """Run imports; a lab_commons module or name missing is re-raised as :class:`CommonsBelowFloor` naming its door.

    With *entry* (the module runs as ``__main__``) the refusal is printed and the process exits 2, no traceback --
    unless *rescue* heals it (:func:`floor_exit`).
    """
    try:
        yield
    except ImportError as missing:
        if (what := _missing(missing)) is None:
            raise
        if entry:
            raise SystemExit(floor_exit(missing, root, rescue)) from missing
        raise CommonsBelowFloor(_refusal(what, root), name=missing.name) from missing

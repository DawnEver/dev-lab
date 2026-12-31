"""A WORKTREE BORROWS A BUILT ENVIRONMENT OF ITS KEY instead of building its own (user ask 2026-12-05).

Measured 2026-12-05 on a box with endpoint protection: every new worktree's ``dep --bootstrap`` built its own
``.venvs/<lock digest>-<stamp>`` (10-15 min each, some failing), while a dozen worktrees cut from one integration
head held the SAME lock digest. The resolution is identical; only the repo's own package differs: it is installed
EDITABLE, as a ``.pth`` naming the building checkout's ``src`` (``_editable_impl_<name>.pth``), so one environment
linked into two worktrees would run the donor's source in both.

THE DESIGN: an OVERLAY. A bootstrap whose :func:`dev_lab.dev.venvfollow.env_key` matches the published, healthy
environment of another worktree of the same repository (:func:`donor`) builds no resolution. It creates a bare venv
from the donor's base interpreter (seconds, no packages) and lays into its ``site-packages``:

* every editable ``.pth`` of the donor whose paths lie in the donor checkout, rewritten to this worktree -- processed
  first, so this worktree's source comes first on ``sys.path``;
* :data:`BORROW_PTH`, sorted last, which ``site.addsitedir``-s the donor's ``site-packages``: every third-party
  package and the donor's own ``.pth`` files (their donor paths land after ours, so they never win).

The overlay is published like any build (``.venv`` -> ``.venvs/<key>-<stamp>``) and carries
:data:`~dev_lab.dev.venvpointer.BORROWED`, the donor environment's path. Console-script shims (every
``[console_scripts]``/``[gui_scripts]`` entry point) are not laid: they embed the donor's interpreter and would run
the donor's source; the project's own are installed over the overlay
(:func:`dev_lab.dev._dep_bootstrap.own_entry_points`). Every OTHER file of the donor's scripts directory is a
native executable a wheel ships (``ruff``, ``typos``) that the hooks start by name; :func:`_carry` links it
(a copy across volumes), since an overlay without it fails every commit.
A repo that declares natives borrows too (D142): its natives' rewritten editables point at this worktree's source,
and :func:`dev_lab.dev._dep_bootstrap.borrow` builds only them into the overlay (``uv pip install --no-deps -e``),
so the dependency layer is shared and only the native module is built per worktree.

A DONOR HOLDS ITS LOCK'S PINS (consumer v1, 2026-12-11): a stamp keys ``pyproject.toml`` + ``uv.lock`` as they were
when it was written, not what the sync installed -- an env stamped at a relocked key still held the old git-pinned
dev-lab, every overlay laid on it imported that kit, and ENV-BEHIND-LOCK refused each lane's commits. So
:func:`unpinned` reads the env's installed git distributions (PEP 610 ``direct_url.json``) against the lock, and a
donor with any mismatch is passed over; :func:`dev_lab.dev.venvfollow.stamp` refuses to stamp one.

RECLAIM SPARES A LENT ENVIRONMENT: :func:`borrowers` names every overlay, in any worktree of the repository, that
reads an environment; :func:`dev_lab.dev.venvcurrent.reclaim` keeps an environment while one does. A LENDING TREE
KEEPS ITS ENVIRONMENTS (incident 2026-12-16: the machine pass took a merged, idle donor's env, and two worktrees'
overlays lost ``lab_commons`` and ``dev_lab`` mid-run): :func:`lends` is the one reason every reclaim of a WHOLE
tree's environments reads -- :func:`dev_lab.dev.machinereclaim.lane_envs`, :func:`dev_lab.dev.reclaim.leases` and
every named removal (:func:`dev_lab.dev.reclaim.removed_approved`, the scratch discard: live 2026-12-17, ``worktrees
--remove`` took a lender and its borrower's verify died on ``No module named 'lab_commons'``). Its line names the
doors: a named removal hands the environment over (:mod:`dev_lab.dev.venvhandover`), or the borrower takes its own.
An overlay whose lender is gone anyway meets :func:`dev_lab.dev.commonsfloor.lender_gone`, never a bare traceback.
"""

from __future__ import annotations

import configparser
import os
import shutil
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev import lockpins
from dev_lab.dev.checkout import worktrees
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import BORROWED, env_checkout, homes, named

__all__ = ['BORROW_PTH', 'borrowers', 'donor', 'lay_overlay', 'lends', 'point', 'site_packages', 'unpinned']

#: The ``.pth`` that adds the donor's ``site-packages``; ``zz`` sorts it after every rewritten editable.
BORROW_PTH: Final = 'zz_borrowed_env.pth'


def site_packages(env: Path) -> Path | None:
    """*env*'s ``site-packages`` (``Lib/site-packages`` on Windows, ``lib/pythonX.Y/site-packages`` on POSIX)."""
    found = [env / 'Lib' / 'site-packages', *sorted(env.glob('lib/python*/site-packages'))]
    return next((one for one in found if one.is_dir()), None)


def _interpreter(env: Path) -> Path:
    return env.joinpath(*VENV_LAYOUTS[os.name][1:])


def _scripts(env: Path) -> Path:
    return _interpreter(env).parent


def _shims(lent: Path) -> frozenset[str]:
    """Every console/gui entry-point name declared under *lent* (a ``site-packages``)."""
    names: set[str] = set()
    for points in lent.glob('*.dist-info/entry_points.txt'):
        parser = configparser.ConfigParser(delimiters=('=',), interpolation=None)
        parser.optionxform = str  # type: ignore[assignment,method-assign]
        try:
            parser.read_string(points.read_text(encoding='utf-8'))
        except configparser.Error, UnicodeDecodeError:
            continue
        for section in ('console_scripts', 'gui_scripts'):
            if parser.has_section(section):
                names.update(name.strip().lower() for name in parser.options(section))
    return frozenset(names)


def _carry(env: Path, prefix: Path, lent: Path) -> None:
    """Link every native executable of *env*'s scripts into *prefix*'s (module docstring)."""
    shims, source, target = _shims(lent), _scripts(env), _scripts(prefix)
    for one in sorted(source.iterdir()):
        stem = one.stem.lower() if os.name == 'nt' else one.name.lower()
        if not one.is_file() or stem in shims or (target / one.name).exists():
            continue
        try:
            os.link(one, target / one.name)
        except OSError:
            shutil.copy2(one, target / one.name)


def unpinned(env: Path, lock: Path) -> str:
    """Each git distribution *env* holds at another commit than *lock* pins, named; ``''`` when all match.

    An overlay is read through to the environment it borrows (:data:`~dev_lab.dev.venvpointer.BORROWED`), its own
    ``site-packages`` first.
    """
    places = [site_packages(env)]
    if (mark := env / BORROWED).is_file():
        places.append(site_packages(Path(mark.read_text(encoding='utf-8').strip())))
    paths = [str(one) for one in places if one is not None]
    seen: dict[str, lockpins.Installed] = {}
    for one in lockpins.installed_git(lambda: metadata.distributions(path=paths)):
        seen.setdefault(one.name, one)  # the first on the path wins, as at import
    try:
        pins = lockpins.locked_git(lock)
    except tomllib.TOMLDecodeError:
        return ''  # a lock uv cannot read either: its sync refused already, so no pin is held against it
    stale = lockpins.mismatches(seen.values(), pins)
    return '; '.join(f'{one.name} installed {one.commit[:12]}, lock pins {pin[:12]}' for one, pin in stale)


def _healthy(env: Path, key: str, stamp_name: str, lock: Path) -> bool:
    stamp = env / stamp_name
    return (
        _interpreter(env).is_file()
        and not (env / BORROWED).exists()
        and site_packages(env) is not None
        and stamp.is_file()
        and stamp.read_text(encoding='utf-8').strip() == key
        and not unpinned(env, lock)
    )


def donor(root: Path, key: str, *, stamp: str, checkouts: tuple[Path, ...] | None = None) -> tuple[Path, Path] | None:
    """``(donor checkout, its environment)``: another worktree's published env whose *stamp* file reads *key*.

    *stamp* is :data:`dev_lab.dev.venvfollow.ENV_STAMP` (passed in: venvfollow imports this module's reader).
    An overlay never donates: only a built environment holds the packages; nor does one whose installed git pins
    differ from *root*'s ``uv.lock`` (:func:`unpinned`).
    """
    if checkouts is None:
        checkouts = tuple(path for path, _ in worktrees(root) or ())
    here = Path(root).resolve()
    for checkout in checkouts:
        if Path(checkout).resolve() == here:
            continue
        env = named(Path(checkout))
        if env is not None and _healthy(env, key, stamp, here / 'uv.lock'):
            return Path(checkout), env
    return None


def _rewritten(pth: Path, donor_root: Path, root: Path) -> str | None:
    """*pth*'s path lines moved from *donor_root* to *root*; ``None`` when it names nothing in the donor checkout."""
    lines, moved = [], False
    base = str(donor_root.resolve())
    for line in pth.read_text(encoding='utf-8').splitlines():
        text, out = line.strip(), line
        if text and not text.startswith(('#', 'import ')):
            try:
                rel = Path(text).resolve().relative_to(base)
            except ValueError:
                pass
            else:
                out, moved = str(Path(root).resolve() / rel), True
        lines.append(out)
    return '\n'.join(lines) + '\n' if moved else None


def lay_overlay(root: Path, prefix: Path, donor_root: Path, env: Path) -> None:
    """Create the overlay at *prefix* for *root*, borrowing *env* (built in *donor_root*); module docstring."""
    _door.run(
        [str(_interpreter(env)), '-m', 'venv', '--without-pip', str(prefix)],
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    lent, own = site_packages(env), site_packages(prefix)
    if lent is None or own is None:
        msg = f'{env} or {prefix} has no site-packages to lay an overlay into'
        raise OSError(msg)
    for pth in sorted(lent.glob('*.pth')):
        if (text := _rewritten(pth, donor_root, root)) is not None:
            (own / pth.name).write_text(text, encoding='utf-8')
    _carry(env, prefix, lent)
    point(prefix, env)


def point(overlay: Path, env: Path) -> None:
    """Make *overlay* read *env*: the ``.pth`` its interpreter follows and the marker the tools read."""
    lent, own = site_packages(env), site_packages(overlay)
    if lent is None or own is None:
        msg = f'{env} or {overlay} has no site-packages to borrow through'
        raise OSError(msg)
    (own / BORROW_PTH).write_text(f'import site; site.addsitedir({str(lent)!r})\n', encoding='utf-8')
    (overlay / BORROWED).write_text(str(env.resolve()), encoding='utf-8')


def borrowers(env: Path, *, checkouts: tuple[Path, ...] | None = None) -> tuple[Path, ...]:
    """Every overlay, in any worktree of *env*'s repository, that borrows *env*."""
    root = env_checkout(env) or env.parent.parent
    if checkouts is None:
        checkouts = tuple(path for path, _ in worktrees(root) or ())
    target = str(env.resolve())
    found = []
    for checkout in checkouts:
        for overlay in sorted(one for home in homes(Path(checkout)) for one in home.iterdir()):
            mark = overlay / BORROWED
            if mark.is_file() and os.path.normcase(mark.read_text(encoding='utf-8').strip()) == os.path.normcase(
                target
            ):
                found.append(overlay)
    return tuple(found)


def lends(tree: Path, *, checkouts: tuple[Path, ...] | None = None) -> str:
    """Why *tree*'s environments stay: ``lends <env> to N overlay(s), first <overlay> -- <doors>``; ``''``: none lent.

    *checkouts* are the worktrees of *tree*'s repository when the caller already listed them; an overlay in *tree*
    itself goes with it and never counts.
    """
    mine = homes(Path(tree))
    others = None if checkouts is None else tuple(c for c in checkouts if Path(c).resolve() != Path(tree).resolve())
    for env in sorted(one for home in mine for one in home.iterdir()):
        users = [u for u in borrowers(env, checkouts=others) if u.parent not in mine] if env.is_dir() else []
        if users:
            borrower = env_checkout(users[0]) or users[0]
            return (
                f'lends {env} to {len(users)} overlay(s), first {users[0]} -- a removal by name hands it to the main '
                f'checkout: {sys.executable} -m dev_lab.dev.worktrees --remove {Path(tree).name}; or give the borrower '
                f'its own: {sys.executable} -m dev_lab.dev.dep --sync --root {borrower}'
            )
    return ''


# ORIGINAL: 2026-12-05, a worktree borrows a built environment of its key
__provenance__ = ('original',)

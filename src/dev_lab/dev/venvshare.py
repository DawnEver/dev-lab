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

The overlay is published like any build (``.venv`` -> ``.venvs/<key>-<stamp>``) and carries :data:`BORROWED`, the
donor environment's path. Console-script shims are not laid (they embed the donor's interpreter): this family
launches ``python -m``. A repo that declares natives builds them from its own source, so it never borrows.

RECLAIM SPARES A LENT ENVIRONMENT: :func:`borrowers` names every overlay, in any worktree of the repository, that
reads an environment; :func:`dev_lab.dev.venvcurrent.reclaim` keeps an environment while one does.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.checkout import worktrees
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import HOME, named

__all__ = ['BORROWED', 'BORROW_PTH', 'borrowers', 'donor', 'lay_overlay', 'site_packages']

#: The file at an overlay's root naming the environment it borrows (one absolute path).
BORROWED: Final = 'borrowed-env.txt'
#: The ``.pth`` that adds the donor's ``site-packages``; ``zz`` sorts it after every rewritten editable.
BORROW_PTH: Final = 'zz_borrowed_env.pth'


def site_packages(env: Path) -> Path | None:
    """*env*'s ``site-packages`` (``Lib/site-packages`` on Windows, ``lib/pythonX.Y/site-packages`` on POSIX)."""
    found = [env / 'Lib' / 'site-packages', *sorted(env.glob('lib/python*/site-packages'))]
    return next((one for one in found if one.is_dir()), None)


def _interpreter(env: Path) -> Path:
    return env.joinpath(*VENV_LAYOUTS[os.name][1:])


def _healthy(env: Path, key: str, stamp_name: str) -> bool:
    stamp = env / stamp_name
    return (
        _interpreter(env).is_file()
        and not (env / BORROWED).exists()
        and site_packages(env) is not None
        and stamp.is_file()
        and stamp.read_text(encoding='utf-8').strip() == key
    )


def donor(root: Path, key: str, *, stamp: str, checkouts: tuple[Path, ...] | None = None) -> tuple[Path, Path] | None:
    """``(donor checkout, its environment)``: another worktree's published env whose *stamp* file reads *key*.

    *stamp* is :data:`dev_lab.dev.venvfollow.ENV_STAMP` (passed in: venvfollow imports this module's reader).
    An overlay never donates: only a built environment holds the packages.
    """
    if checkouts is None:
        checkouts = tuple(path for path, _ in worktrees(root) or ())
    here = Path(root).resolve()
    for checkout in checkouts:
        if Path(checkout).resolve() == here:
            continue
        env = named(Path(checkout))
        if env is not None and _healthy(env, key, stamp):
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
    (own / BORROW_PTH).write_text(f'import site; site.addsitedir({str(lent)!r})\n', encoding='utf-8')
    (prefix / BORROWED).write_text(str(env.resolve()), encoding='utf-8')


def borrowers(env: Path, *, checkouts: tuple[Path, ...] | None = None) -> tuple[Path, ...]:
    """Every overlay, in any worktree of *env*'s repository, that borrows *env*."""
    root = env.parent.parent
    if checkouts is None:
        checkouts = tuple(path for path, _ in worktrees(root) or ())
    target = str(env.resolve())
    found = []
    for checkout in checkouts:
        home = Path(checkout) / HOME
        for overlay in sorted(home.iterdir()) if home.is_dir() else ():
            mark = overlay / BORROWED
            if mark.is_file() and os.path.normcase(mark.read_text(encoding='utf-8').strip()) == os.path.normcase(
                target
            ):
                found.append(overlay)
    return tuple(found)

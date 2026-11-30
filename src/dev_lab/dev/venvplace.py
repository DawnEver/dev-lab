"""VENVS AND BUILD TREES LIVE WHERE THE MACHINE DECLARES: ``[storage] roots`` ``venvs`` and ``build`` are honored.

Measured 2026-11-30 (v1 #1 64948, 65080): on a Windows box whose profile is its own small volume, every worktree venv
cost a full 4.2 GB because uv's cache sat on another volume and uv fell back from hardlinks to copies; repeated
rebuilds filled the 58.6 GB profile disk. ``lab_commons.storage`` already declared the kinds, but nothing placed a
venv or a cargo target by them. So:

* :func:`place` -- before ``dep`` builds, a checkout whose ``venvs`` kind is bound gets ``ROOT/.venvs`` as a link
  (a junction on Windows) to its own home under the bound root, :func:`home` (``<root>/<checkout name>/.venvs``).
  Every reader of :mod:`dev_lab.dev.venvpointer` is unchanged: a published env still resolves to ``.../.venvs/<n>``.
  Bind the root on the uv cache's volume and hardlinks work again: an extra venv costs almost nothing.
* :func:`cargo_target` -- a bound ``build`` kind is each checkout's cargo target (``<root>/<checkout name>``), passed
  to cargo as ``--target-dir`` (:func:`dev_lab.dev.cargostep.argv`) and to a maturin build as ``CARGO_TARGET_DIR``.
* ``python -m dev_lab.dev.venvplace [--root R] [--move]`` -- reports where the checkout's venvs and the uv cache live
  and whether they share a volume; ``--move`` moves an existing in-tree ``.venvs`` to the bound home (it refuses while
  a run lives in the checkout) and re-points ``.venv`` at the moved environment.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from lab_commons import storage as _storage
from lab_commons.log import emit

from dev_lab.dev import liverun, venvcurrent
from dev_lab.dev._dep_reuse import RECORD
from dev_lab.dev.devdeclared import uv_env
from dev_lab.dev.storage import kind_root
from dev_lab.dev.venvpointer import HOME, POINTER, is_link

if sys.platform == 'win32':
    import _winapi

__all__ = ['cargo_env', 'cargo_target', 'home', 'main', 'move', 'place', 'prepare', 'report']


def _bound(kind: str, tree: Path, declared: _storage.Storage | None) -> Path | None:
    declared = _storage.declared() if declared is None else declared
    found = kind_root(kind, tree, declared=declared) if kind in declared.roots else None
    return None if found is None else found / Path(tree).resolve().name


def home(tree: Path, *, declared: _storage.Storage | None = None) -> Path | None:
    """*tree*'s environments home under the bound ``venvs`` root; ``None`` when the kind is not bound."""
    found = _bound('venvs', tree, declared)
    return None if found is None else found / HOME


def cargo_target(tree: Path, *, declared: _storage.Storage | None = None) -> Path | None:
    """*tree*'s cargo target under the bound ``build`` root; ``None`` (cargo's in-tree default) when not bound."""
    return _bound('build', tree, declared)


def cargo_env(tree: Path, *, declared: _storage.Storage | None = None) -> dict[str, str]:
    """``{'CARGO_TARGET_DIR': ...}`` for a build under *tree* when ``build`` is bound; else nothing."""
    target = cargo_target(tree, declared=declared)
    return {} if target is None else {'CARGO_TARGET_DIR': str(target)}


def _link(link: Path, target: Path) -> None:
    if sys.platform == 'win32':
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def place(tree: Path, *, declared: _storage.Storage | None = None) -> str | None:
    """Link ``tree/.venvs`` to its bound :func:`home` when it does not exist yet; the line saying what was done.

    An in-tree ``.venvs`` holding environments is left as it is, and the line names the ``--move`` door.
    """
    target = home(tree, declared=declared)
    link = Path(tree) / HOME
    if target is None or (is_link(link) and link.resolve() == target.resolve()):
        return None
    if link.exists() and any(link.iterdir()):
        return (
            f'{link} holds environments on this volume while [storage] roots binds venvs to {target}: '
            f'move them with {sys.executable} -m dev_lab.dev.venvplace --root {tree} --move'
        )
    if link.exists():
        link.rmdir()
    target.mkdir(parents=True, exist_ok=True)
    _link(link, target)
    return f'placed: {link} -> {target} (the declared venvs root)'


def prepare(tree: Path, environment: dict[str, str], *, dry_run: bool) -> None:
    """Before ``dep`` builds: :func:`place` *tree*'s venvs (said); point *environment*'s cargo at its root."""
    if not dry_run and (placed := place(tree)):
        emit(placed)
    environment.update(cargo_env(tree))


def _volume(path: Path) -> int | None:
    for here in (path, *path.parents):
        if here.exists():
            return here.stat().st_dev
    return None


def report(tree: Path, *, uv_cache: str | None, declared: _storage.Storage | None = None) -> list[str]:
    """Where *tree*'s environments live, the uv cache, and whether hardlinks between them can work."""
    venvs = (Path(tree) / HOME).resolve()
    target = home(tree, declared=declared)
    lines = [f'venvs: {venvs}' + ('' if target is None else f' (declared home {target})')]
    if uv_cache:
        same = _volume(venvs) == _volume(Path(uv_cache))
        verdict = 'same volume: hardlinks' if same else 'ANOTHER volume: uv copies every file into each venv'
        lines.append(f'uv cache: {uv_cache} -- {verdict}')
        if not same and target is None:
            lines.append(f'door: bind [storage] roots venvs on the volume of {uv_cache} in the machine file')
    if target is not None and not is_link(Path(tree) / HOME):
        lines.append(f'door: {sys.executable} -m dev_lab.dev.venvplace --root {tree} --move')
    return lines


def move(tree: Path, *, declared: _storage.Storage | None = None) -> str:
    """Move *tree*'s in-tree ``.venvs`` to its bound home and re-point ``.venv``; the line saying what was done.

    Raises:
        RuntimeError: ``venvs`` is not bound, or a run lives in the checkout (named, with its door).

    """
    target = home(tree, declared=declared)
    if target is None:
        msg = 'venvs is not bound on this machine: declare [storage] roots venvs (on the uv cache volume) first'
        raise RuntimeError(msg)
    link = Path(tree) / HOME
    if is_link(link) or not link.exists():
        return place(tree, declared=declared) or f'{link} already is the declared home {target}'
    if runs := liverun.live_runs(Path(tree)):
        msg = f'{tree} has live runs ({liverun.describe(runs)}): stop them, then re-run --move'
        raise RuntimeError(msg)
    pointer = Path(tree) / POINTER
    published = pointer.resolve().name if is_link(pointer) else None
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(link), str(target))
    _link(link, target)
    if published is not None:
        venvcurrent.publish(Path(tree), target / published)
        (target / published / RECORD).unlink(missing_ok=True)  # its shims name the old path: the next sync rebuilds
    return f'moved: {link} -> {target}; run {sys.executable} -m dev_lab.dev.dep --sync to rebuild its entry points'


def main(argv: Sequence[str] | None = None) -> int:
    """Report the checkout's venv placement, or ``--move`` it to the declared home."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.venvplace', description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--move', action='store_true', help='move the in-tree .venvs to the declared venvs root')
    args = parser.parse_args(argv)
    if args.move:
        try:
            emit(move(args.root))
        except RuntimeError as why:
            emit(f'REFUSED: {why}', err=True)
            return 1
        return 0
    for line in report(args.root, uv_cache=uv_env(dict(os.environ), door='venvplace').get('UV_CACHE_DIR')):
        emit(line)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

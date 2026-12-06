"""A ``dep`` bootstrap's steps around its syncs: the host prerequisites, then the Python-first phase order.

Carved out of :mod:`dev_lab.dev.dep` so the door stays inside the module-size band. :func:`in_phases` is the order
of :mod:`dev_lab.dev.nativelane`: a bootstrap whose declared natives must build publishes the Python env first, then
-- unless the lane opted out -- runs the boxed native build and republishes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lab_commons.log import emit

from dev_lab.dev import (
    _dep_project,
    _dep_python,
    buildidentity,
    nativelane,
    toolchain,
    venvcurrent,
    venvfollow,
    venvprune,
    venvshare,
    worktreeseeds,
)
from dev_lab.dev._dep_aftersync import after_sync
from dev_lab.dev._dep_build import NativeBuild
from dev_lab.dev._dep_network import CHILD_WALL_S, failure_line, run_change
from dev_lab.dev._dep_publish import publish_built
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import POINTER

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.liverun import Census

__all__ = [
    'borrow',
    'build_natives',
    'floor_after',
    'in_phases',
    'prerequisites',
    'reborrows',
    'settle',
    'sync_refusal',
    'unbuildable',
]


def unbuildable(root: Path, environment: dict[str, str], *, dry_run: bool) -> str | None:
    """Why *root*'s native build cannot start in *environment* (a rustup that can choose no toolchain), else ``None``.

    Asked BEFORE the build: no attempt changes what rustup has no answer to, and maturin's traceback names no door.
    """
    gap = None if dry_run else toolchain.unchosen_toolchain(root, environment)
    return None if gap is None else gap.line()


def floor_after(root: Path, census: Census) -> None:
    """After a sync: the build itself may have crossed the disk floor, so sweep again; say what still holds it."""
    if short := venvprune.make_room(root, census=census):
        emit(f'[dep] {short}')


def prerequisites(root: Path, *, run: Callable[..., Any], environment: dict[str, str]) -> str:
    """A bootstrap's first step: seed the worktree, name every host gap, fetch a missing Python; why not, or ``''``."""
    for line in worktreeseeds.seed(root):
        emit(line)
    for gap in toolchain.diagnose(root):
        emit(gap.line())
    return _dep_python.fetch_python(root, run=run, environment=environment)


def borrow(
    root: Path, natives: dict[str, str], *, run: Callable[..., Any], census: Census, environment: dict[str, str]
) -> int | None:
    """Publish an overlay on another worktree's built env of *root*'s key (:mod:`.venvshare`); ``None``: build.

    Runs inside the bootstrap's :func:`~dev_lab.dev.venvcurrent.exclusive_build`. Declared *natives* are built from
    THIS worktree's source into the overlay's own ``site-packages`` (:func:`build_natives`), unless the lane holds its
    native build back. A borrow that fails to lay or to build is dropped and named, and the bootstrap builds as
    before: borrowing only ever saves a build.
    """
    key = venvfollow.env_key(root)
    if (found := venvshare.donor(root, key, stamp=venvfollow.ENV_STAMP)) is None:
        return None
    donor_root, env = found
    prefix = venvcurrent.fresh(root)
    try:
        venvshare.lay_overlay(root, prefix, donor_root, env)
        held = nativelane.held_back(root) if natives else ''
        why = None if held or not natives else build_natives(root, prefix, natives, run=run, environment=environment)
    except (OSError, subprocess.CalledProcessError) as exc:
        held, why = '', str(exc)
    if why:
        venvcurrent.abandon(prefix)
        emit(f'[dep] could not borrow {env} ({why}); building {root}`s own environment instead')
        return None
    emit(f'[dep] borrowing {env} (built in {donor_root} at this env key): an overlay, no resolution built')
    if held:
        emit(held)
    if code := publish_built(root, prefix, Path(root) / POINTER, ok=True, census=census):
        return code
    venvfollow.stamp(root, key)
    return after_sync(root, str(venvfollow.venv_python(root)), run=run)


def build_natives(
    root: Path, prefix: Path, natives: dict[str, str], *, run: Callable[..., Any], environment: dict[str, str]
) -> str | None:
    """Build each of *root*'s *natives* from its own source into the overlay at *prefix*, stamped; why not, or ``None``.

    ``uv pip install --no-deps --reinstall -e <crate>`` with the overlay's interpreter writes into the overlay's own
    ``site-packages``, which precedes the borrowed one on ``sys.path``: this worktree's native shadows the donor's.
    The build runs boxed and cargo ``--locked`` like a sync's (:class:`~dev_lab.dev._dep_build.NativeBuild`).
    """
    if (uv := shutil.which('uv')) is None:
        return 'building natives into an overlay requires uv on PATH'
    found = buildidentity.sources(root)
    python = prefix.joinpath(*VENV_LAYOUTS[os.name][1:])
    argv = [uv, 'pip', 'install', '--python', str(python), '--no-deps', '--reinstall']
    for name in sorted(natives):
        argv += ['-e', str(found[name])]
    build = NativeBuild.of(argv, root)
    if code := run_change(
        build.argv, verb=argv, run=run, timeout=CHILD_WALL_S, cwd=root, environment={**environment, **build.env}
    ):
        return f'the native build exited {code}'
    if why := build.refusal():
        return why
    buildidentity.stamp(prefix, natives)
    carried = buildidentity.installed(prefix)
    if missed := sorted(name for name, built in natives.items() if carried.get(name) != built):
        return f'the native(s) {", ".join(missed)} are not installed stamped in {prefix} after the build'
    return None


def reborrows(live: Path, natives: dict[str, str]) -> bool:
    """Whether a sync of an overlay *live* lays a fresh overlay: a declared native's inputs moved since its build.

    The env key (the lock) is the donor's and unchanged, so only the native part is rebuilt; the native's staleness
    is its build identity (:mod:`.buildidentity`), never the env key, which must still match the donor's.
    """
    return (live / venvshare.BORROWED).is_file() and bool(buildidentity.reinstall(live, natives))


def in_phases(
    root: Path,
    live: Path,
    natives: dict[str, str],
    sync: Callable[..., int],
    *,
    census: Census,
    first: bool,
) -> int:
    """Run *sync* (``sync(natives, flags, census=...)``) once, or -- a bootstrap whose natives build -- twice.

    The first sync leaves *natives* out and publishes; a source-only lane stops there, saying how to turn the build
    back on; otherwise the second builds them boxed, from the env just published, and republishes when it lands.
    """
    rebuilt = buildidentity.reinstall(live, natives)  # natives whose inputs the live env's build does not carry
    # A source-only lane never asks the box, first bootstrap or not: measured on a consumer 2026-12-03, a lane
    # whose env already existed took the one-sync path, rebuilt its natives and waited on the 8 GB claim.
    if not ((first or nativelane.opted_out(root)) and rebuilt):
        return sync(natives, rebuilt, census=census)
    if code := sync({}, nativelane.python_only(root, natives), census=census):
        return code
    if stop := nativelane.held_back(root):
        emit(stop)
        return 0
    emit(nativelane.queued(root))
    if code := sync(natives, buildidentity.reinstall(live, natives), census=census):
        emit(nativelane.pending(root))
    return code


def settle(
    root: Path,
    prefix: Path,
    live: Path,
    command: Sequence[str],
    returncode: int | None,
    *,
    dry_run: bool,
    relocked: bool,
    python: str,
    run: Callable[..., Any],
    environment: dict[str, str],
    census: Census,
) -> int:
    """After one sync into *prefix*: publish it (or drop a failed one), stamp it, name what failed, follow up."""
    stale = publish_built(root, prefix, live, ok=not returncode, census=census)
    if not dry_run and not returncode:  # venvfollow: this env IS current for its inputs (v1 #1 67672)
        venvfollow.stamp(root, venvfollow.env_key(root))
    _dep_project.name_a_stale_lock(command, root, failed=bool(returncode), run=run, environment=environment)
    _dep_python.name_an_unfit_python(command, root, failed=bool(returncode))
    synced = not dry_run and not returncode
    if synced:
        floor_after(root, census)
    elif not dry_run:
        emit(sync_refusal(root, prefix, returncode, failure_line()))
    return returncode or (after_sync(root, python, run=run, relocked=relocked) if synced else 0) or stale


def sync_refusal(root: Path, prefix: Path, returncode: int | None, cause: str) -> str:
    """The ONE closing line of a failed sync: its cause (uv's last line) and its door, so no run ends on a warning.

    Measured 2026-12-05: uv's ``Failed to bytecode-compile ... received: ""`` (endpoint protection holding the fresh
    files) ended a bootstrap with no ``.venv`` and only uv's warning on screen.
    """
    said = cause or f'exit code {returncode}'
    door = f're-run `dep --bootstrap {root}`; if it repeats, ask for an endpoint-protection exclusion of {prefix}'
    if 'bytecode-compile' not in said:
        door = f're-run `dep --bootstrap {root}`; if it repeats, fix the cause uv named above'
    return f'REFUSED: uv sync exited {returncode} and {prefix} was not published -- cause: {said} -- door: {door}'

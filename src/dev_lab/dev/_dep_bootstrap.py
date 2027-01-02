"""A ``dep`` bootstrap's steps around its syncs: the host prerequisites, then the Python-first phase order.

Carved out of :mod:`dev_lab.dev.dep` so the door stays inside the module-size band. :func:`in_phases` is the order
of :mod:`dev_lab.dev.nativelane`: a bootstrap whose declared natives must build publishes the Python env first, then
-- unless the lane opted out -- runs the boxed native build and republishes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lab_commons.log import emit

from dev_lab.dev import (
    _dep_project,
    _dep_python,
    buildidentity,
    heavybox,
    hook_install,
    hostclass,
    nativelane,
    nativeprebuilt,
    toolchain,
    venvcurrent,
    venvfollow,
    venvprune,
    venvshare,
    worktreeseeds,
)
from dev_lab.dev._dep_aftersync import after_sync
from dev_lab.dev._dep_network import CHILD_WALL_S, failure_line, run_change
from dev_lab.dev._dep_publish import publish_built
from dev_lab.dev.checkoutfollow import primary
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import POINTER

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.liverun import Census

__all__ = [
    'borrow',
    'floor_after',
    'hooks_wired',
    'in_phases',
    'overlay_natives',
    'own_entry_points',
    'prerequisites',
    'settle',
    'sync_refusal',
    'unbuildable',
    'unpublished',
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
    root: Path,
    *,
    run: Callable[..., Any],
    census: Census,
    natives: Callable[[Path], int] | None = None,
    environment: dict[str, str] | None = None,
) -> int | None:
    """Publish an overlay on another worktree's built env of *root*'s key (:mod:`.venvshare`); ``None``: build.

    A repo that declares natives hands *natives*, which builds only its native modules into the laid overlay from
    this worktree's source (D142: the dependency layer is shared); a failure drops the overlay and builds as before.
    The project's own entry points are installed into it the same way (:func:`own_entry_points`, under
    *environment*), and a failure there drops it too.

    Runs inside the bootstrap's :func:`~dev_lab.dev.venvcurrent.exclusive_build`. A borrow that fails to lay is
    dropped and named, and the bootstrap builds as before: borrowing only ever saves a build.

    THE MAIN CHECKOUT NEVER BORROWS (2026-12-31): the hooks of every session on the host run from its environment, so
    it may not hang on a lane that ends; and an overlay holds no package file of its own, so a process already
    running through ``.venv`` lost ``dev_lab/dev/native_session.json`` the moment the pointer moved to one.
    """
    key = venvfollow.env_key(root)
    if primary(Path(root)) or (found := venvshare.donor(root, key, stamp=venvfollow.ENV_STAMP)) is None:
        return None
    donor_root, env = found
    prefix = venvcurrent.fresh(root)
    try:
        venvshare.lay_overlay(root, prefix, donor_root, env)
    except (OSError, subprocess.CalledProcessError) as exc:
        venvcurrent.abandon(prefix)
        emit(f'[dep] could not borrow {env} ({exc}); building {root}`s own environment instead')
        return None
    what, code = 'building the natives', natives(prefix) if natives is not None else 0
    if not code:
        what, code = 'installing the entry points', own_entry_points(root, prefix, run=run, environment=environment)
    if code:
        venvcurrent.abandon(prefix)
        emit(f'[dep] {what} over borrowed {env} exited {code}; building {root}`s own environment instead')
        return None
    emit(f'[dep] borrowing {env} (built in {donor_root} at this env key): an overlay, no resolution built')
    if code := publish_built(root, prefix, Path(root) / POINTER, ok=True, census=census):
        return code
    if refused := venvfollow.stamp(root, key):
        emit(refused)
        return 1
    return after_sync(root, str(venvfollow.venv_python(root)), run=run)


def overlay_natives(
    root: Path,
    natives: dict[str, str],
    build: Callable[[Path], int],
    run: Callable[..., Any],
    environment: dict[str, str],
) -> Callable[[Path], int] | None:
    """What puts *root*'s *natives* into a borrowed overlay at a prefix: *build*, or a prebuilt fetch; ``None``: none.

    A source-only lane or a held native build never asks the box for the native price: it fetches, as the unborrowed
    path does. It had borrowed an environment and heard neither a wheel nor ``NATIVE-PREBUILT-ABSENT`` (2027-01-02).
    Without a wheel the overlay stands, and empty *natives* (``--no-native``) ask for none.
    """
    if not natives:
        return None
    if nativelane.asks_native(root, natives):
        return build
    if not nativeprebuilt.enabled(root):
        return None

    def fetch(prefix: Path) -> int:
        if (wheels := nativeprebuilt.resolved(root, natives)) is None:
            emit(nativeprebuilt.absent(root, natives))
            return 0
        python, uv = str(prefix.joinpath(*VENV_LAYOUTS[os.name][1:])), shutil.which('uv') or 'uv'
        return nativeprebuilt.installing(
            buildidentity.stamped(lambda: 0, prefix, natives),
            root=root,
            wheels=wheels,
            uv=uv,
            python=python,
            prefix=prefix,
            run=run,
            env=environment,
        )()

    return fetch


def own_entry_points(
    root: Path, prefix: Path, *, run: Callable[..., Any], environment: dict[str, str] | None = None
) -> int:
    """Install *root*'s project editable into the overlay at *prefix* when it declares entry points; the exit code.

    An overlay lays no console shim of the donor's (each embeds the donor's interpreter, :mod:`.venvshare`), so a
    borrowed ``.venv`` had ``python`` but not ``<project>`` until a second ``dep --sync`` (2026-12-17). ``--no-deps``
    installs nothing but the project: its shims then embed the overlay's own interpreter. A project with no
    ``[project.scripts]``/``[project.gui-scripts]`` runs nothing, and a NATIVE root project is the natives' build.
    The install may fetch the project's build backend from an index, so it runs through the retry door.
    """
    try:
        manifest = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return 0
    project, kinds = manifest.get('project', {}), ('scripts', 'gui-scripts')
    declared = any(project.get(kind) or kind in project.get('dynamic', ()) for kind in kinds)
    virtual = manifest.get('tool', {}).get('uv', {}).get('package', True) is False  # uv installs no such project
    if not declared or virtual or any(source == root for source, _ in buildidentity.sources(root).values()):
        return 0
    python, uv = str(prefix.joinpath(*VENV_LAYOUTS[os.name][1:])), shutil.which('uv') or 'uv'
    argv = [uv, 'pip', 'install', '--python', python, '--no-deps', '--reinstall', '-e', str(root)]
    return run_change(argv, run=run, timeout=CHILD_WALL_S, cwd=root, environment=environment)


def in_phases(
    root: Path,
    live: Path,
    natives: dict[str, str],
    sync: Callable[..., int],
    *,
    census: Census,
    first: bool,
    no: bool = False,
) -> int:
    """Run *sync* (``sync(natives, flags, census=...)``) once, or -- a bootstrap whose natives build -- twice.

    The first sync leaves *natives* out and publishes; a source-only lane stops there, saying how to turn the build
    back on; otherwise the second builds them boxed, from the env just published, and republishes when it lands.
    With the prebuilt switch on (:mod:`dev_lab.dev.nativeprebuilt`), a wheel for every native is fetched and installed
    beside ONE Python-only sync instead; a source-only lane without one hears :func:`nativeprebuilt.absent`.
    *no* (``--no-native``) runs only the Python-only sync: a hook kit needs no native, verify still does.
    """
    if no:  # `dep --no-native`, the hook kit's door (ENV-BEHIND-LOCK): the lock's Python packages, no build, no claim
        return sync({}, nativelane.python_only(root, natives), census=census)
    rebuilt = buildidentity.reinstall(live, natives)  # natives whose inputs the live env's build does not carry
    prebuilt = nativeprebuilt.enabled(root) and (bool(rebuilt) or nativeprebuilt.fetched(live))
    if prebuilt and (wheels := nativeprebuilt.resolved(root, natives)) is not None:
        return sync(natives, nativelane.python_only(root, natives), census=census, wheels=wheels)
    if prebuilt:
        emit((nativeprebuilt.absent if nativelane.opted_out(root) else nativeprebuilt.unheld)(root, natives))
    # A source-only lane never asks the box, first bootstrap or not: measured on a consumer 2026-12-03, a lane
    # whose env already existed took the one-sync path, rebuilt its natives and waited on the 8 GB claim.
    # A light host (hostclass) likewise never asks the box: a 4-core seat met the 8 GB claim mid-way (2026-12-06).
    if not ((first or nativelane.opted_out(root) or hostclass.native_build_held()) and rebuilt):
        return sync(natives, rebuilt, census=census)
    if code := sync({}, nativelane.python_only(root, natives), census=census):
        return code
    if stop := nativelane.held_back(root):
        emit(stop)
        return 0
    build = lambda: sync(natives, buildidentity.reinstall(live, natives), census=census)  # noqa: E731
    if code := nativelane.while_queued(root, build, heavybox.build_admitted):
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
    if not dry_run and not returncode and (refused := venvfollow.stamp(root, venvfollow.env_key(root))):
        emit(refused)  # venvfollow: stamped only when it holds its lock's pins (v1 #1 67672, 2026-12-11)
        returncode = 1
    _dep_project.name_a_stale_lock(command, root, failed=bool(returncode), run=run, environment=environment)
    _dep_python.name_an_unfit_python(command, root, failed=bool(returncode))
    synced = not dry_run and not returncode
    if synced:
        floor_after(root, census)
    elif not dry_run:
        emit(sync_refusal(root, prefix, returncode, failure_line()))
    return returncode or (after_sync(root, python, run=run, relocked=relocked) if synced else 0) or stale


def hooks_wired(root: Path) -> bool:
    """Wire *root*'s hooks after a published bootstrap (:func:`hook_install.rewire`), saying what it did; ``True``.

    The post-checkout follow that otherwise wires them is off in a lane made with ``-c lab.venvFollow=false``
    (2026-12-16: two such lanes' first push was refused by HOOKS-ARE-WIRED).
    """
    if said := hook_install.rewire(root):
        emit(f'[dep] {said}')
    return True


def unpublished(root: Path, before: Path) -> str:
    """The closing line of a bootstrap that ended without publishing an env: its cause and its door."""
    return (
        f'REFUSED: the bootstrap of {root} published no environment ({root / POINTER} still names {before}) -- '
        f'cause: the refusal above (a box that did not admit a build names it `not admitted: <reason>`) -- door: '
        f'{nativelane.bootstrap_line(root)} once the cause clears; a lane that needs no native: '
        f'{nativelane.door_line(root, "off")} first'
    )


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

"""The family's ONE door for mutating a Python environment, decided by STATE rather than by TEXT.

THE INVARIANT, and everything here is derived from it: **no verdict may cite an environment it did
not run in.** Exactly two hazards follow, and neither of them mentions a tool name:

* **H1 -- mutation DURING a run.** A verdict computes its ``env_key`` when the run ENDS, so a swap at
  minute three of a thirty-minute suite yields a key naming an environment the tests never executed
  in. ``env_key`` STRUCTURALLY cannot catch this, so it must be PREVENTED -- the target environment's
  :class:`~dev_lab.dev.envseat.EnvironmentSeat`, which every run holds and this door takes.
* **H2 -- mutation BETWEEN runs.** Every stored verdict becomes a statement about a dead environment.
  This IS catchable, and the remedy is to RETIRE the verdict anchors -- :func:`retire_anchors`.

WHAT THIS REPLACES, AND WHY A BLOCKLIST COULD NOT DO IT. The instrument before this was a list of
command SPELLINGS (``uv add``, ``pip install``) matched against the text a shell was about to run.
Measured 2026-09-16, it failed in BOTH directions at once, from ONE cause:

* TOO STRICT -- it blocked ``uv pip list`` (read-only), it blocked ``uv run`` inside a SIBLING repo
  with its own independent virtualenv, and it blocked a read-only analysis script merely because the
  words appeared inside a heredoc.
* TOO LOOSE -- ``maturin develop``, ``python setup.py develop``, ``poetry install``, ``conda install``
  and ``make install-dev`` mutate the same environment and match no pattern in it.

The cause of both is the same: the question is about STATE -- which environment is about to move, and
whether a verdict is in flight for THAT environment -- and no amount of pattern is a measurement. So
the door identifies the TARGET interpreter (or the named bootstrap prefix), never the invoking
interpreter's environment by accident. Verdicts and mutations hold the same environment-scoped
seat on the box ledger for their whole operation; a run's cores and memory are a separate claim. A mutation of B
therefore remains permitted while a verdict runs in A, and neither direction of the start race
can overlap a mutation and a verdict in one environment.

THE TWO-LAYER SHAPE THIS LEAVES BEHIND. PREVENT where prevention is cheap and decidable (the lock),
DETECT where prevention is impossible (the key). An unenumerated spelling that dodges any remaining
blocklist is still caught at verdict time by the key, so the blocklist stops being load-bearing for
CORRECTNESS and becomes a signpost pointing here.

RESOLUTION IS ALLOWED, AND THAT IS THE ONE PLACE THIS DIFFERS FROM THE PRIOR ART IT GENERALIZES.
``consumer-a``'s ``scripts/gate/native_install.py`` installs with ``--no-index --no-deps``,
because its subject is "this must be OUR OWN wheel, built from this checkout, and not a dependency at
all" -- there, resolving is the hazard. For genuine dependency work resolving is the entire POINT, so
:attr:`Mode.RESOLVE` is the default and :attr:`Mode.PINNED` keeps the narrow behavior available for
a caller whose subject is a local artifact.

THE PORT NAMES PROJECT-OWNED VERDICT ANCHORS. The exclusion is not a port answer: it is the TARGET
environment's seat, keyed by its prefix, so a run holding another environment (or the machine's CPU
seat) is never a reason to refuse. A missing anchor declaration is reported as a gap. Target snapshots
use the authoritative envkey reader in the target
interpreter, including a new environment that cannot import lab_commons yet.

THE ORDERING ASYMMETRY IS INHERITED AND IS WHAT MAKES A CRASH SAFE: the lock is checked BEFORE the
change and the anchors are retired AFTER it, so a crash in between leaves anchors that a later
``env=`` comparison refuses anyway. The failure mode is a stale REFUSAL, never a stale PASS.

ONE CORRECTION TO THE PRIOR ART, ON PURPOSE. ``native_install.py`` prints "the environment is
unchanged" when pip exits non-zero and retires nothing. A failed install is not a promise that
nothing moved -- pip can fail after writing files -- so this recomputes the key and retires on a
failure exactly as it does on a success. The claim is then MEASURED instead of assumed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dev_lab.dev import _dep_rescue
from dev_lab.dev.commonsfloor import floor_exit, importing, refused
from dev_lab.dev.harness import child_env


def _rescue(missing: str, argv: Sequence[str] | None = None) -> int | None:
    """A sync or bootstrap whose lab-commons is stale rebuilds from the lock with plain uv (:mod:`._dep_rescue`)."""
    root = _dep_rescue.rescue_argv(sys.argv[1:] if argv is None else argv)
    return None if root is None else _dep_rescue.rescue(root, missing)


with importing(entry=__name__ == '__main__', rescue=_rescue):
    import lab_commons.launch as _door
    from lab_commons import envkey as envkey_module
    from lab_commons.box import Refused
    from lab_commons.census import processes
    from lab_commons.envkey import env_key, env_manifest
    from lab_commons.log import emit

    from dev_lab.dev import (
        _dep_cli,
        _dep_local,
        _dep_plan,
        _dep_project,
        _dep_python,
        buildidentity,
        depneeds,
        devdeclared,
        toolchain,
        venvcurrent,
        venvfollow,
        venvprune,
        worktreeseeds,
    )
    from dev_lab.dev._dep_aftersync import after_sync, retire_anchors
    from dev_lab.dev._dep_build import NativeBuild
    from dev_lab.dev._dep_network import CHILD_WALL_S, init_submodules, run_change
    from dev_lab.dev._dep_pip import Mode, Version, pip_argv
    from dev_lab.dev._dep_publish import publish_built
    from dev_lab.dev._dep_report import Report
    from dev_lab.dev.envseat import EnvironmentSeat
    from dev_lab.dev.liverun import Census, env_in_use, executing_from
    from dev_lab.dev.nativelock import UnlockedNative

__all__ = [
    'CHILD_WALL_S',
    'NO_ANCHORS_DECLARED',
    'HeldEnvironmentError',
    'Port',
    'Report',
    'current_env_key',
    'init_submodules',
    'main',
    'mutate',
    'retire_anchors',
]

#: The same, for the other half. A moved key with nowhere to remedy it is still a moved key.
NO_ANCHORS_DECLARED: Final = (
    'NO VERDICT ANCHORS DECLARED: this repo stores no verdict for a moved env_key to retire, so H2 '
    'is DETECTED here and not remediable. Remedy: pass Port(anchor_paths=...) once this repo keeps '
    'citable verdicts; until then, treat any verdict taken before this change as void.'
)


class HeldEnvironmentError(RuntimeError):
    """A verdict is in flight for this environment, so the environment must not move under it."""


@dataclass(frozen=True, slots=True)
class Port:
    """ONE repo's answers to the two questions that are not measurable from here.

    *anchor_paths* names verdicts owned by the target project: None is undeclared, () is declared
    and empty. WHO MAY BLOCK A CHANGE is not a port answer -- it is whoever holds the target
    environment's seat, read by the door itself.

    *key* is an optional injected reader. Otherwise the authoritative environment manifest is
    measured in the target interpreter, not in whichever interpreter bootstrapped it.
    """

    name: str
    anchor_paths: Callable[[], Sequence[Path]] | None = None
    key: Callable[[], str] | None = None

    def anchors(self) -> tuple[Path, ...] | None:
        """Declared verdict anchors, or ``None`` when this repo declares none."""
        return None if self.anchor_paths is None else tuple(self.anchor_paths())

    def env_key(self, python: str | None = None) -> str:
        """The key of the environment as it is RIGHT NOW -- called once before and once after."""
        return self.key() if self.key is not None else _dep_local.keyed(*_snapshot(python))


def current_env_key() -> str:
    """The environment key of THIS interpreter, read fresh. The shared half of H2, free to every repo."""
    return env_key(env_manifest())


def _held_refusal(name: str, refused: Refused, prefix: str, wait_s: float) -> HeldEnvironmentError:
    """H1, PREVENTED: the seat was not granted; the refusal names who holds it, or the queue ahead when nobody does."""
    if not EnvironmentSeat.holders(prefix):
        return HeldEnvironmentError(
            f'{name}: {refused}. Nothing holds this environment: the box queue is ahead of it after waiting '
            f'{wait_s:.0f} s (its bound). `python -m lab_commons.box claims` names what holds the room; re-issue '
            f'when it drains; nothing else is required.'
        )
    return HeldEnvironmentError(
        f'{name}: a verdict is running in this environment ({refused}). Its env_key is '
        f'computed when the run ENDS, so mutating this environment now would make that verdict name '
        f'an environment it never tested. Wait for that run to finish and re-issue; nothing else is '
        f'required.'
    )


def mutate(
    requirements: Sequence[str],
    *,
    port: Port,
    mode: Mode = Mode.RESOLVE,
    version: Version = Version.IDENTIFIES,
    run: Callable[..., Any] = _door.run,
    dry_run: bool = False,
    timeout: float = CHILD_WALL_S,
    python: str | None = None,
    census: Census = processes,
) -> Report:
    """THE DOOR. Measure the environment, refuse a live verdict, change it, retire what it invalidated.

    *run* is injected so a control can drive this function itself rather than a re-implementation of
    it; it is called exactly as :func:`subprocess.run` is and its ``returncode`` is what is reported.

    **THE SEAM CARRIES THE ARGV AND MUST NOT COMPOSE IT.** *run* receives exactly the list this
    function reports as :attr:`Report.argv`; a *run* that appends a flag on the way past makes that
    attribute a declaration that lies, and the report is the only thing a reader ever sees. That is
    not a rule asking for restraint -- it is why *mode* and *version* are parameters HERE: every
    question a caller has ever needed to answer by wrapping *run* is answerable by naming a fact,
    and :func:`pip_argv` turns the fact into the flag. If a new flag is needed, the deliverable is
    the enum member that implies it.

    A dry run performs every CHECK and no mutation -- including no retirement, because a dry run that
    deleted an anchor would have mutated the very thing it reports on -- and takes no claim on the box: a held
    environment is a line of its plan (:mod:`dev_lab.dev._dep_plan`), never a refusal.

    Raises:
        ValueError: *requirements* is empty. A bare ``pip install`` names nothing to change, so
            there is no change whose safety this could be deciding.
        HeldEnvironmentError: a run holds the target environment's seat, or any live process executes
            from it; the refusal names it. Never from a dry run.

    """
    if not requirements:
        msg = (
            'a dependency change with no requirement names nothing, so there is nothing whose safety '
            'this door could decide. Name the distributions to install, or make no call.'
        )
        raise ValueError(msg)
    prefix = sys.prefix if python is None else _snapshot(python)[0]
    argv = pip_argv(requirements, mode=mode, version=version, python=python)
    return _change(
        argv, port=port, prefix=prefix, python=python, run=run, dry_run=dry_run, timeout=timeout, census=census
    )


def _snapshot(python: str | None) -> tuple[str, str]:
    """Read the target with stdlib only; an empty venv need not import lab_commons."""
    if python is None:
        return sys.prefix, current_env_key() + buildidentity.native_suffix(Path(sys.prefix))  # a rebuild moves it
    script = (
        'import json,runpy,sys; '
        'm=runpy.run_path(sys.argv[1]); '
        'print(json.dumps([sys.prefix,m["env_key"](m["env_manifest"]())]))'
    )
    completed = _door.run(
        [python, '-I', '-c', script, str(Path(envkey_module.__file__))],
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=60,
    )
    prefix, key = json.loads(completed.stdout)
    return str(prefix), str(key) + buildidentity.native_suffix(Path(prefix))


def _key(port: Port, target: str | None) -> str:
    """The key of the environment *target* runs in (this interpreter's for ``None``); a missing one has none."""
    return port.env_key(target) if target is None or Path(target).is_file() else 'missing-environment'


def _change(
    argv: Sequence[str],
    *,
    port: Port,
    prefix: str,
    python: str | None,
    run: Callable[..., Any],
    dry_run: bool,
    timeout: float = CHILD_WALL_S,
    cwd: Path | None = None,
    environment: dict[str, str] | None = None,
    census: Census = processes,
    then: Callable[[], int] | None = None,
    base: str | None = None,
    builds: bool = True,
) -> Report:
    """Hold the seat, refuse an environment any live process executes from, run *argv* (retried when it resolves).

    With *base* the change builds a NEW environment beside the live one whose interpreter *base* is (dev-lab #632):
    the key before is the live one's, and a build that failed is never published, so the key did not move.
    A dry run CLAIMS NOTHING on the box -- no seat, no cores, no memory: its plan names what would refuse the run.
    """
    gaps: list[str] = []
    if (declared := port.anchors()) is None:
        gaps.append(NO_ANCHORS_DECLARED)
    if dry_run:
        users = executing_from(prefix, census=census)
        gaps.extend(_dep_plan.blockers(prefix, env_in_use(port.name, prefix, users) if users else ''))
        return Report(port.name, prefix, tuple(argv), None, _key(port, base or python), None, (), tuple(gaps))
    build = NativeBuild.of(
        list(argv), cwd, builds=builds
    )  # a native build runs in the box at its measured cost; a seat asks none
    try:
        if build.env:  # cargo runs --locked at the cores it claimed, even for a caller that handed no env (v1 #1278)
            environment = {**(child_env() if environment is None else environment), **build.env}
        with EnvironmentSeat(prefix, f'dep:{port.name}').held():
            if users := executing_from(prefix, census=census):
                raise HeldEnvironmentError(env_in_use(port.name, prefix, users))
            before = _key(port, base or python)
            returncode = None
            try:
                returncode = run_change(
                    build.argv, verb=argv, run=run, timeout=timeout, cwd=cwd, environment=environment
                )
                if why := build.refusal():
                    why = f'{port.name}: {why}'
                    raise HeldEnvironmentError(why)
                if not returncode and then is not None:
                    returncode = then()  # in the SAME seat: nothing runs between the sync and what lands on it
            finally:
                after = before if base is not None and returncode != 0 else _key(port, python)
                retired = retire_anchors(declared) if declared and after != before else ()
            return Report(port.name, prefix, tuple(argv), returncode, before, after, retired, tuple(gaps))
    except Refused as exc:
        raise _held_refusal(port.name, exc, prefix, 0.0) from exc


def main(
    argv: Sequence[str] | None = None,
    *,
    run: Callable[..., Any] = _door.run,
    cwd: Path | None = None,
    census: Census = processes,
) -> int:
    """Bootstrap, sync or lock-upgrade the named worktree's own environment, with declared full extras.

    A sibling declared local (``--local NAME``, or the machine file's ``[dep] local``) is overlaid on the synced
    lock (:mod:`dev_lab.dev._dep_local`); with none declared the sync IS the lock.
    """
    parser = _dep_cli.parser(__doc__ or '')
    args = parser.parse_args(argv)
    locking = args.lock_upgrade is not None
    if why := _dep_cli.argv_error(args, locking=locking):
        parser.error(why)
    if (root := _dep_project.target_or_refused(args.bootstrap or args.lock_upgrade or args.root, cwd)) is None:
        return 2
    try:
        if args.dry_run:
            return _run(args, root, locking=locking, run=run, census=census)
        with venvcurrent.exclusive_build(root, census=census):
            return _run(args, root, locking=locking, run=run, census=census)
    except ImportError as missing:  # a lab-commons name imported INSIDE a function, past the load-time floor
        if (code := floor_exit(missing, root, lambda what: _rescue(what, argv))) is None:
            raise
        return code
    except Exception as exc:  # a known refusal, or a kit that cannot read the family file (commonsfloor)
        if (code := refused(exc, root, (venvcurrent.BuildBusy, devdeclared.UvCacheRefused), say=emit)) is None:
            raise
        return code


def _unbuildable(root: Path, environment: dict[str, str], *, dry_run: bool) -> str | None:
    """Why *root*'s native build cannot start in *environment* (a rustup that can choose no toolchain), else ``None``.

    Asked BEFORE the build: no attempt changes what rustup has no answer to, and maturin's traceback names no door.
    """
    gap = None if dry_run else toolchain.unchosen_toolchain(root, environment)
    return None if gap is None else gap.line()


def _floor_after(root: Path, census: Census) -> None:
    """After a sync: the build itself may have crossed the disk floor, so sweep again; say what still holds it."""
    if short := venvprune.make_room(root, census=census):
        emit(f'[dep] {short}')


def _prerequisites(root: Path, *, run: Callable[..., Any], environment: dict[str, str]) -> str:
    """A bootstrap's first step: seed the worktree, name every host gap, fetch a missing Python; why not, or ``''``."""
    for line in worktreeseeds.seed(root):
        emit(line)
    for gap in toolchain.diagnose(root):
        emit(gap.line())
    return _dep_python.fetch_python(root, run=run, environment=environment)


def _run(
    args: argparse.Namespace,
    root: Path,
    *,
    locking: bool,
    run: Callable[..., Any],
    census: Census,
) -> int:
    """One ``dep`` run on *root*; a building one runs under :func:`venvcurrent.exclusive_build`."""
    base, selected, paths = _dep_project.read_project(root, args.extra or depneeds.task_extras(root))
    live = Path(base).parent.parent
    if Path(base).is_file() and Path(_snapshot(base)[0]).resolve() != live.resolve():
        msg = f'{base} does not execute in its own environment {live}'
        raise ValueError(msg)
    environment = devdeclared.uv_env(child_env(drop=('VIRTUAL_ENV',)), door='dep')  # the declared uv cache, else uv's
    if why := (
        init_submodules(root, dry_run=args.dry_run)
        or _unbuildable(root, environment, dry_run=args.dry_run)
        or (None if args.dry_run else venvprune.make_room(root, census=census))  # under the floor: sweep, re-measure
    ):
        emit(f'REFUSED: {why}')
        return 1
    bootstrapping = args.bootstrap is not None and not args.dry_run
    if bootstrapping and (why := _prerequisites(root, run=run, environment=environment)):
        emit(f'REFUSED: {why}')
        return 1
    if locking:
        code = _dep_project.lock_upgrade(
            root, base, run=run, dry_run=args.dry_run, environment=environment, packages=args.upgrade_package
        )
        if code:
            return code
    prefix, python = venvcurrent.target(root, base, live, side_by_side=not args.dry_run)
    environment['UV_PROJECT_ENVIRONMENT'] = str(prefix)
    try:
        command = _dep_project.uv_command(
            root,
            base,
            selected,
            frozen=args.bootstrap is not None or locking,
        )
        rebuilt = buildidentity.reinstall(live, natives := buildidentity.declared(root))  # stale natives rebuild
        command += rebuilt
        overlay = _dep_local.step(
            root, args.local, uv=command[0], python=python, prefix=prefix, run=run, env=environment
        )
    except (*_dep_project.REFUSALS, _dep_local.OverlayRefused) as exc:
        emit(f'REFUSED: {exc}')
        publish_built(root, prefix, live, ok=False, census=census)
        return 1
    port = Port(name=str(root), anchor_paths=lambda: paths)
    try:
        result = _change(
            command,
            port=port,
            prefix=str(prefix),
            python=python,
            base=base if prefix != live else None,
            run=run,
            dry_run=args.dry_run,
            cwd=root,
            environment=environment,
            census=census,
            then=buildidentity.stamped(overlay, prefix, natives),
            builds=bool(rebuilt),  # unmoved native inputs ask no build claim
        )
    except (HeldEnvironmentError, UnlockedNative) as exc:
        emit(f'REFUSED: {exc}')
        return 1
    emit(result.render())
    stale = publish_built(root, prefix, live, ok=not result.returncode, census=census)
    if not args.dry_run and not result.returncode:  # venvfollow: this env IS current for its inputs (v1 #1 67672)
        venvfollow.stamp(root, venvfollow.env_key(root))
    _dep_project.name_a_stale_lock(command, root, failed=bool(result.returncode), run=run, environment=environment)
    _dep_python.name_an_unfit_python(command, root, failed=bool(result.returncode))
    synced = not args.dry_run and not result.returncode
    if synced:
        _floor_after(root, census)
    return result.returncode or (after_sync(root, python, run=run, relocked=locking) if synced else 0) or stale


if __name__ == '__main__':
    raise SystemExit(main())

"""A dependency sync that builds native code runs IN THE BOX at its measured cost (:mod:`dev_lab.dev.heavybox`).

:meth:`NativeBuild.of` decides once per sync: a checkout tracking a cargo workspace builds natively, so its sync
argv is wrapped in a box run claiming :func:`~dev_lab.dev.heavybox.build_cost` -- the box's measure of this repo's
last build of the same native source (keyed by its origin), at least the declared cold
estimate for a changed one -- admitted within ``BUILD_WAIT_S``; a pure-Python
sync, a sync inside a claim and an unenforced platform run the argv as is. :meth:`NativeBuild.refusal` reads the
box's record back: the measure is learned for the next claim, and a refusal or a kill is named with its door.

THE WALL IS MEASURED TOO (live 2026-12-17: a release compile on 1 CPU outlived the fixed 1800 s wall, rustc died 143 and
only cargo's exit 101 was said, so every retry was stopped the same way). A build its box wall stopped is named as
such, with its seconds and cores, and the core-seconds it had run are learned as a floor (:data:`WALLED_PRODUCER`):
the next claim asks :func:`build_wall`. A wall past what an environment build may run is refused up front
(:class:`NoNativeHere`), and the caller's own bound sits past the box's queue and wall (:meth:`NativeBuild.bound`), so
the box's wall -- the one that records -- is the one that ends a slow build.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from lab_commons.box import ProcessEnd, read_ended
from lab_commons.compute import learned
from lab_commons.log import emit

from dev_lab.dev import buildidentity, cargostep, heavybox, nativelock, venvcurrent
from dev_lab.dev.platformparts import origin_url

__all__ = ['WALLED_PRODUCER', 'WALL_GROWTH', 'NativeBuild', 'NoNativeHere', 'build_wall']

#: Under what the learned table keeps the core-seconds a native build had run when its box wall stopped it, keyed by
#: its build profile: a FLOOR of its need, never lowered. Its peak is 0 -- it never prices memory -- and it is written
#: as an exit because the table keeps only priced rows (``learned.PRICED_ENDINGS`` drops a wall kill): the row IS the
#: floor, as an asked row is its ask.
WALLED_PRODUCER: Final = 'dep:native-build:walled'
#: How far past the work a wall kill proved the next wall sits: a build needing N walls is learned in log2 N stops.
WALL_GROWTH: Final = 2.0


class NoNativeHere(ValueError):
    """A native build this host cannot grant: the wall it was learned to need outlives its environment build."""


def _walled_key(profile: str) -> tuple[str, ...]:
    return (profile,) if profile else ()


def build_wall(repo: str, profile: str, cpu: float) -> int:
    """The wall in seconds a native build of *repo* under *profile* claims on *cpu* cores.

    :data:`heavybox.BUILD_WALL_S` until one was stopped at its wall; then the core-seconds learned
    (:data:`WALLED_PRODUCER`) times :data:`WALL_GROWTH`, over *cpu*, never below it.
    """
    walled = learned.run_of(repo, WALLED_PRODUCER, _walled_key(profile)) if repo else None
    if walled is None:
        return heavybox.BUILD_WALL_S
    return max(heavybox.BUILD_WALL_S, math.ceil(walled.cpu_s * WALL_GROWTH / max(cpu, 1.0)))


def _grantable(wall_s: int) -> bool:
    """Whether a build within *wall_s* (after its queue) ends while its environment build is still believed live."""
    return wall_s + heavybox.BUILD_WAIT_S <= venvcurrent.BUILD_WALL_S


def _past_grant(tree: str, wall_s: int, cpu: float) -> str:
    return (
        f'the native build of {tree} needs a {wall_s} s wall on {cpu:g} CPU (learned from the walls that stopped it), '
        f'past the {venvcurrent.BUILD_WALL_S:.0f} s an environment build may run. {heavybox.NO_NATIVE_HERE_DOOR}'
    )


def _origin(root: Path) -> str:
    """*root*'s origin, the key its builds are learned under; ``''`` (nothing learned) when it has none."""
    try:
        return origin_url(root)
    except OSError, ValueError:
        return ''


@dataclass(frozen=True)
class NativeBuild:
    """The argv one sync runs, the repo its build is learned under, and the box record to read (``None``: unboxed)."""

    argv: list[str]
    repo: str
    record: Path | None
    source: str = ''
    #: What the native build runs under: cargo ``--locked`` (:data:`nativelock.LOCKED_ENV`) at the cores the box claim
    #: declared (:func:`heavybox.build_env`); ``{}`` when nothing native builds.
    env: dict[str, str] = field(default_factory=dict[str, str])
    #: The profile the build runs and is learned under (:func:`heavybox.fit_build`); ``''`` the default.
    profile: str = ''
    #: The tree built, the cores the box claim declared and the wall it runs within (:func:`build_wall`).
    tree: str = ''
    cpu: float = 0.0
    wall_s: int = 0

    @classmethod
    def of(cls, argv: list[str], cwd: Path | None, *, builds: bool = True) -> NativeBuild:
        """*argv* boxed at the build cost when it *builds* native code of *cwd*'s cargo workspace, else as is.

        A sync that rebuilds no native (its inputs unchanged since the live environment's stamps) asks nothing
        beyond its seat (v1 #1 65300: a no-build sync refused for a build claim on a box full of editors).
        A build whose commit tracks no ``Cargo.lock`` raises :class:`nativelock.UnlockedNative` before it runs, one
        whose learned wall no environment build can grant :class:`NoNativeHere`.
        """
        if cwd is None or not builds or not (workspaces := cargostep.tracked_workspaces(cwd)):
            return cls(list(argv), '', None)
        nativelock.refuse(cwd)
        repo = _origin(cwd)
        source = ':'.join(buildidentity.identity((cwd / one).parent) for one in workspaces)
        cost = heavybox.build_cost(native=True, repo=repo, source=source)
        unboxed = not cost or sys.platform in heavybox.UNENFORCED_PLATFORMS
        reach = math.inf if unboxed else heavybox.reach_mem_gb()  # no box: nothing to fit, a host profile still runs
        cost, profile, profile_env, note = heavybox.fit_build(cost, repo=repo, source=source, reach_gb=reach)
        if note:
            emit(note, err=True)
        if unboxed:
            return cls(list(argv), repo, None, source, {**nativelock.LOCKED_ENV, **profile_env}, profile)
        wall_s = build_wall(repo, profile, cost['cpu'])
        if not _grantable(wall_s):
            raise NoNativeHere(_past_grant(str(cwd), wall_s, cost['cpu']))
        record = Path(tempfile.gettempdir()) / f'dep-build-{os.getpid()}.json'
        record.unlink(missing_ok=True)
        boxed = heavybox.build_boxed(argv, cost, root=cwd, outcome=record, wall_s=wall_s)
        env = {**nativelock.LOCKED_ENV, **heavybox.build_env(cost), **profile_env}
        return cls(boxed, repo, record, source, env, profile, str(cwd), cost['cpu'], wall_s)

    def bound(self, timeout: float) -> float:
        """The caller's bound on the run: *timeout* past the box's own queue and wall when boxed, so the box ends it."""
        return timeout if self.record is None else timeout + heavybox.BUILD_WAIT_S + self.wall_s

    def refusal(self) -> str | None:
        """After the run: learn what the box measured; why the build did not complete, or ``None``."""
        if self.record is None:
            return None
        try:
            ended = read_ended(self.record)
            if isinstance(ended, ProcessEnd) and ended.reason == 'wall':
                return self._walled(ended)
            return heavybox.learn_build(self.repo, self.record, self.source, profile=self.profile)
        finally:
            self.record.unlink(missing_ok=True)

    def _walled(self, ended: ProcessEnd) -> str:
        """Learn the core-seconds a build its box wall stopped had run (a floor); name the stop and its door."""
        if self.repo:
            key = _walled_key(self.profile)
            known = learned.run_of(self.repo, WALLED_PRODUCER, key)
            work = max(ended.cpu_s, ended.wall_s * self.cpu, 0.0 if known is None else known.cpu_s)
            run = learned.Run(0.0, work, max(ended.wall_s, 1e-3))
            learned.record_run(self.repo, WALLED_PRODUCER, key, run, ended=learned.EXITED)
        wall_s = build_wall(self.repo, self.profile, self.cpu)
        said = (
            f'the native build of {self.tree} was stopped by its box wall after {ended.wall_s:.0f} s on {self.cpu:g} '
            f'CPU (exit {ended.returncode}): not a compile error -- a cargo exit 101 or rustc 143 printed with it is '
            f'that stop. '
        )
        if not self.repo:
            return f'{said}Nothing learns it here (the tree has no origin). {heavybox.NO_NATIVE_HERE_DOOR}'
        if not _grantable(wall_s):
            return said + _past_grant(self.tree, wall_s, self.cpu)
        return said + f'The next sync claims a {wall_s} s wall (learned); re-issue it.'

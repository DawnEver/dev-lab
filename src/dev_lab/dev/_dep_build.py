"""A dependency sync that builds native code runs IN THE BOX at its measured cost (:mod:`dev_lab.dev.heavybox`).

:meth:`NativeBuild.of` decides once per sync: a checkout tracking a cargo workspace builds natively, so its sync
argv is wrapped in a box run claiming :func:`~dev_lab.dev.heavybox.build_cost` -- the box's measure of this repo's
last build (keyed by its origin), the declared estimate before one -- admitted within ``BUILD_WAIT_S``; a pure-Python
sync, a sync inside a claim and an unenforced platform run the argv as is. :meth:`NativeBuild.refusal` reads the
box's record back: the measure is learned for the next claim, and a refusal or a kill is named with its door.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from dev_lab.dev import cargostep, heavybox
from dev_lab.dev.platformparts import origin_url

__all__ = ['NativeBuild']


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

    @classmethod
    def of(cls, argv: list[str], cwd: Path | None, *, builds: bool = True) -> NativeBuild:
        """*argv* boxed at the build cost when it *builds* native code of *cwd*'s cargo workspace, else as is.

        A sync that rebuilds no native (its inputs unchanged since the live environment's stamps) asks nothing
        beyond its seat (v1 #1 65300: a no-build sync refused for a build claim on a box full of editors).
        """
        if cwd is None or not builds or not cargostep.tracked_workspaces(cwd):
            return cls(list(argv), '', None)
        repo = _origin(cwd)
        cost = heavybox.build_cost(native=True, repo=repo)
        if not cost or sys.platform in heavybox.UNENFORCED_PLATFORMS:
            return cls(list(argv), repo, None)
        record = Path(tempfile.gettempdir()) / f'dep-build-{os.getpid()}.json'
        record.unlink(missing_ok=True)
        return cls(heavybox.build_boxed(argv, cost, root=cwd, outcome=record), repo, record)

    def refusal(self) -> str | None:
        """After the run: learn what the box measured; why the build did not complete, or ``None``."""
        if self.record is None:
            return None
        try:
            return heavybox.learn_build(self.repo, self.record)
        finally:
            self.record.unlink(missing_ok=True)

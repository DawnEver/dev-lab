"""WHAT A HEAD RUNS: the full suite on the integration tip, else only what its diff reaches (user ruling 2026-11-07).

One PR's tests finish within an hour. :func:`scope_of` is the scope a candidate is claimed at
(:mod:`dev_lab.dev.forgeschedule`); an INCREMENTAL cluster run submits :class:`ReachedFiles` as
``RunSpec.only`` (:func:`scoped_files`), the files
:func:`dev_lab.dev.forgecarry.reached_tests` selects.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from lab_commons.compute.model import INTEGRATION, REQUEST
from lab_commons.hpc.shell import FULL, INCREMENTAL

from dev_lab.dev import cargostep
from dev_lab.dev.forgecarry import reached_tests
from dev_lab.dev.increment import affected
from dev_lab.dev.lanepolicy import load_policy

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgerunstate import Run

__all__ = ['AWAITING', 'FULL_SUITE_LABEL', 'ReachedFiles', 'awaiting_of', 'longest_of', 'scope_of', 'scoped_files']

#: The label that asks a PR head for the FULL suite instead of what its diff reaches (:func:`scope_of`).
FULL_SUITE_LABEL: Final = 'forge:full'

#: ``(marker, seconds)`` pairs: a test that carries the marker and takes longer runs only where a promotion or a person
#: asks for it (:func:`awaiting_of`). ``awaits_reference``: no recorded reference judges it (user ruling 2026-12-30);
#: ``before_promotion``: whether or not one does (user ruling 2026-12-31). The run record names each one left out.
AWAITING: Final = (('awaits_reference', 300.0), ('before_promotion', 900.0))


def awaiting_of(run: Run) -> tuple[tuple[str, float], ...]:
    """What *run* sets aside (``RunSpec.awaiting``): :data:`AWAITING` on a PR head, nothing on a FULL run.

    A FULL run is what a promotion reads (:func:`dev_lab.dev.increment.stands`), what ``forge request full`` asks and
    what the label :data:`FULL_SUITE_LABEL` asks; it takes every answer an earlier run holds, so it adds the long ones
    alone. The markers are the tested repo's and the times the run's own: no list of ids is kept.
    """
    return AWAITING if run.scope == INCREMENTAL else ()


def longest_of(run: Run) -> int | None:
    """The most seconds one test of *run* may take (``RunSpec.longest_s``): 15 minutes on a PR head, else no bound here.

    The bound of the tests a promotion waits for is every other test's too. Without the marker six tests climbed from
    2700 s to two hours, for each kill doubles what a test is priced at (2027-01-02, integrator D281). A crate of the
    cargo part is a build with its tests, not one test: its own wall stands.
    """
    if run.scope != INCREMENTAL or run.platform == cargostep.PART:
        return None
    return int(max(seconds for _marker, seconds in AWAITING))


def scope_of(kind: str, labels: Sequence[str]) -> str:
    """The scope a part of a *kind* head runs at: FULL on the integration tip, else INCREMENTAL.

    User ruling 2026-11-07 (one PR's tests within an hour): the full suite runs only on the integration ref's
    tip; every other head runs only the test files its diff from the integration branch reaches
    (:func:`dev_lab.dev.forgecarry.reached_tests`), the rest standing on the integration tip's verdict. A head
    labeled :data:`FULL_SUITE_LABEL` asks for the full suite; a request is always full.
    """
    if kind in {INTEGRATION, REQUEST} or FULL_SUITE_LABEL in labels:
        return FULL
    return INCREMENTAL


class ReachedFiles(frozenset[str]):
    """Test FILE paths read as :attr:`lab_commons.hpc.shell.RunSpec.only`: a node id is in it when its file is.

    :func:`lab_commons.hpc.run.submit_run` keeps a collected id ``in`` *only* and a collection error whose path
    an element of *only* names; a set of files answers both, so every id of a reached file runs, parametrized
    and class-held ones too, and a reached file that fails to collect is still reported.
    """

    __slots__ = ()

    def __contains__(self, node: object) -> bool:
        """Whether *node* (an id or a path) lies in one of these files."""
        return isinstance(node, str) and frozenset.__contains__(self, node.split('::', 1)[0])


def scoped_files(root: Path, run: Run) -> ReachedFiles | None:
    """What an INCREMENTAL *run* submits: the test files its diff reaches; ``None`` -- everything -- otherwise.

    A FULL run, a reach in doubt and a reach of nothing all run everything
    (:func:`dev_lab.dev.forgecarry.reached_tests`). An integration run naming a base runs what ``git diff base sha``
    reaches (:func:`dev_lab.dev.increment.affected`, D141).
    """
    if run.base:
        tests = affected(root, run.base, run.sha)
        return ReachedFiles(tests) if tests else None
    if run.scope != INCREMENTAL:
        return None
    reached = reached_tests(root, load_policy(root).integration, run.sha)
    return ReachedFiles(reached) if reached else None


__provenance__ = ('original',)

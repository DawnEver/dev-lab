"""Who produces a commit's part, and the door that gets it produced: forge Actions (``ci``) or a serve host.

A repo binds its ``tests`` role (:mod:`dev_lab.dev.roles`) to ``ci`` or to ``hpc``. Bound to ``ci``, forge Actions
posts the base rows, the declared hosted parts (:func:`~dev_lab.dev.roles.producible`) and ``tests/security``; no
serve host ever claims them (:func:`dev_lab.dev.forgeschedule.candidates` returns nothing there), so a ``pending``
posted for a serve host to claim would sit unclaimed. Every other part is a serve host's.

:func:`by_ci` is the one reading of that split; :func:`door` the remedy a missing part names: CI's is to run
``ci.yml`` on the head's branch (``forge request full`` dispatches it), a serve host's to wait for its claim or
re-queue a stalled one.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from lab_commons.hpc.declared import pyproject_at

from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, SECURITY_CONTEXT
from dev_lab.dev.hostedparts import hosted_parts
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.roles import CI, TESTS, Unbound, producible, roles_at

__all__ = ['CI_DOOR', 'SERVE_DOOR', 'by_ci', 'door', 'tests_kind']

#: A part forge Actions produces: its ci.yml run on the head's branch.
CI_DOOR: Final = (
    'forge Actions produces it (tests bound to ci), no serve host claims it: run ci.yml on its branch with '
    'python -m dev_lab.dev.forge request full --sha {sha}, then gh run list --workflow ci.yml'
)
#: A part a serve host produces: its claim, or a re-queue of a stalled one.
SERVE_DOOR: Final = (
    'a `dev_lab.dev.forge serve` host having every resource it needs claims and produces it; a claim stalled: '
    'python -m dev_lab.dev.forge request full --sha {sha}'
)


def tests_kind(root: Path) -> str:
    """The kind of executor *root*'s ``tests`` role is bound to; ``''`` when unbound (no producer known)."""
    try:
        return roles_at(root).kind(TESTS)
    except Unbound:
        return ''


def by_ci(root: Path, sha: str, tests: str) -> Callable[[str], bool]:
    """Whether forge Actions produces a context of *sha* (``tests/<part>`` or ``tests/security``) under *tests*."""
    if tests != CI:
        return lambda _context: False
    try:
        hosted = frozenset(hosted_parts(pyproject_at(root, sha)))
    except ValueError:
        hosted = frozenset()

    def produced(context: str) -> bool:
        if context == SECURITY_CONTEXT:
            return True
        part = context.removeprefix(CONTEXT_PREFIX)
        return producible(CI, part, hosted=hosted, optional=())

    return produced


def door(root: Path, sha: str, tests: str) -> Callable[[str], str]:
    """The door a missing part of *sha* names (by part name), per its producer under *tests*."""
    ci = by_ci(root, sha, tests)
    return lambda name: (CI_DOOR if ci(part_context(name)) else SERVE_DOOR).format(sha=sha)


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

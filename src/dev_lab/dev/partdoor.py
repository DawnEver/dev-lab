"""Who produces a commit's part, and the door that gets it produced: forge Actions (``ci``) or a serve host.

A repo binds its ``tests`` role (:mod:`dev_lab.dev.roles`) to ``ci`` or to ``hpc``. Bound to ``ci``, forge Actions
posts the base rows, the declared hosted parts (:func:`~dev_lab.dev.roles.producible`) and ``tests/security``; no
serve host ever claims them (:func:`dev_lab.dev.forgeschedule.candidates` returns nothing there), so a ``pending``
posted for a serve host to claim would sit unclaimed. Every other part is a serve host's.

:func:`by_ci` is the one reading of that split; :func:`door` the remedy a missing part names: CI's is to run
``ci.yml`` on the head's branch (``forge request full`` dispatches it), a serve host's to wait for its claim or
re-queue a stalled one. :func:`verdict_door` is the remedy a verdict that does not stand names: a part forge Actions
RAN and left unsettled (an ``error``, e.g. shards that resolved two interpreters) is claimed by no serve host and
waits for nothing, so its one door is ``forge request full`` dispatching ``ci.yml`` again on the head's branch
(:mod:`dev_lab.dev.forgerequestfull`); anything else is waited for, or re-queued. :func:`tests_producer` names who
produces a repo's parts.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from lab_commons.hpc.declared import pyproject_at

from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, SECURITY_CONTEXT
from dev_lab.dev.hostedparts import hosted_parts
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.roles import CI, TESTS, Unbound, producible, roles_at

__all__ = [
    'CI_DOOR',
    'RERUN_DOOR',
    'SERVE_DOOR',
    'WAIT_DOOR',
    'by_ci',
    'door',
    'tests_kind',
    'tests_producer',
    'verdict_door',
]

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

#: A part forge Actions ran and left unsettled ({parts}): ci.yml dispatched again on the head ({target}) re-runs it.
RERUN_DOOR: Final = (
    'forge Actions ran {parts} and left it unsettled; no serve host claims it: '
    'python -m dev_lab.dev.forge request full {target} re-runs ci.yml on the head'
)
#: Any other problem of a verdict: its producer has yet to settle it, or a stalled claim is re-queued.
WAIT_DOOR: Final = 'wait for it, or python -m dev_lab.dev.forge request full'

#: A problem :func:`dev_lab.dev.platformparts.parts_of` says of a ``tests/<part>`` whose latest status is unsettled.
_UNSETTLED: Final = re.compile(
    rf'(?P<context>{re.escape(CONTEXT_PREFIX)}\S+) is (?P<state>\w+) \(.* -- not a settled part'
)


def tests_producer(root: Path) -> str:
    """Who produces a ``tests/<part>``: the family's ``tests`` role binding for *root*'s repo."""
    try:
        return f'the tests role, {roles_at(root).of(TESTS)}'
    except (ValueError, OSError) as why:
        return f'the tests role (its binding unreadable here: {why})'


def verdict_door(problems: Sequence[str], ci: Callable[[str], bool], head: str, pr: int = 0) -> str:
    """The door a verdict of *head* (PR *pr*, ``0`` when none is at hand) that does not stand over *problems* names.

    A part *ci* (whether forge Actions produces a context) produces whose latest status is unsettled but no
    ``pending`` run still running (an ``error``: its run finished) names :data:`RERUN_DOOR`, by ``--pr`` or else
    ``--sha``; every other problem keeps :data:`WAIT_DOOR`, after it when both are present.
    """
    found = [hit for problem in problems if (hit := _UNSETTLED.match(problem))]
    ran = sorted({hit['context'] for hit in found if hit['state'] != 'pending' and ci(hit['context'])})
    if not ran:
        return WAIT_DOOR
    rerun = RERUN_DOOR.format(parts=', '.join(ran), target=f'--pr {pr}' if pr else f'--sha {head}')
    return rerun if len(ran) == len(problems) else f'{rerun}; otherwise {WAIT_DOOR}'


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

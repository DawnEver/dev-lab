"""SINCE WHEN A REF'S PART HAS WAITED -- its queue age, surviving the pushes that replace its tip.

A candidate is a ref's newest sha (coalesced), so dating it by that sha's commit time restarted the aging term at
every push: a branch pushed more often than a saturated pool reached it never aged past the tips ahead of it and
never got a verdict (measured 2026-12-07, a v1 integration branch pushed every 30-60 min, ~40 tips ahead). A part
now waits since the commit time of the OLDEST first-parent ancestor of the tip still lacking it: the walk goes back
from the tip and stops at the first commit carrying any status of the part (a host reached it: claimed, passed or
failed), at the integration branch (another ref's queue), or after :data:`DEPTH` commits. Carved out of
``forgeschedule`` to keep it inside the module-size band.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.fetchedrefs import commit_times, first_parents
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX
from dev_lab.dev.forgestatus import CommitStatus

__all__ = ['DEPTH', 'waiting_since', 'walks']

#: The git executable every read here runs.
_GIT: Final = shutil.which('git') or 'git'

#: How many predecessors of a tip are read at most: each unsettled one is a status read per pass.
DEPTH: Final = 12
_GIT_TIMEOUT_S: Final = 120
_TRACKING: Final = 'refs/remotes/origin/'

#: A tip's first-parent predecessors with their commit times, newest first (:func:`walks`).
type Walk = list[tuple[str, datetime]]


def waiting_since(
    root: Path,
    tip: str,
    parts: Sequence[str],
    history: Callable[[str], Sequence[CommitStatus]],
    *,
    integration: str,
    tip_at: datetime,
    walked: Walk | None = None,
) -> dict[str, datetime]:
    """Each of *parts* (the tip lacks them) -> since when its ref has waited for it (module docstring).

    *walked* is the tip's walk already read for many tips at once (:func:`walks`); ``None`` reads it here.
    """
    since = dict.fromkeys(parts, tip_at)
    if not parts:
        return since
    if walked is None:
        ancestors = first_parents(root, tip, DEPTH, not_on=integration)  # integration '': its own branch, walked whole
        whens = commit_times(root, ancestors)
    else:
        ancestors, whens = [sha for sha, _ in walked], dict(walked)
    open_ = set(parts)
    for sha in ancestors:
        if not open_ or sha not in whens:
            break
        reached = {one.context.removeprefix(CONTEXT_PREFIX) for one in history(sha)}
        open_ -= reached
        for part in open_:
            since[part] = whens[sha]
    return since


def walks(root: Path, tips: Mapping[str, str], depth: int = DEPTH) -> dict[str, Walk]:
    """Each tip's :data:`Walk` of up to *depth* predecessors, none on origin's ``tips[tip]`` (``''``: no stop).

    ONE ``git log --first-parent --stdin`` per stop (a PR tip stops at integration, integration's own tip at
    nothing, bounded by *depth* per tip) -- not two git processes per candidate (7 s of a v1 queue, 2026-12-08).
    A tip git cannot read walks nothing.
    """
    stops: dict[str, list[str]] = {}
    for tip, stop in tips.items():
        stops.setdefault(stop, []).append(tip)
    out: dict[str, Walk] = {}
    for stop, group in stops.items():  # each tip walks only the graph read with ITS stop
        if not stop:
            for tip in group:
                out[tip] = _walk(tip, _log(root, [tip], ('-n', str(depth + 1))) or {}, depth)
            continue
        found = _log(root, [*group, '--not', f'{_TRACKING}{stop}'], ())
        for tip in group:
            graph = found if found is not None else _log(root, [tip, '--not', f'{_TRACKING}{stop}'], ()) or {}
            out[tip] = _walk(tip, graph, depth)  # one unreadable tip fails the whole log: each is then read alone
    return out


def _walk(tip: str, graph: Mapping[str, tuple[str, datetime]], depth: int) -> Walk:
    walk: Walk = []
    at = graph[tip][0] if tip in graph else ''
    while at in graph and len(walk) < depth:
        walk.append((at, graph[at][1]))
        at = graph[at][0]
    return walk


def _log(root: Path, stdin: Sequence[str], extra: Sequence[str]) -> dict[str, tuple[str, datetime]] | None:
    """``{commit: (first parent, commit time)}`` of one first-parent ``git log``; ``None`` when git cannot read it."""
    done = _door.run(
        [_GIT, '-C', str(root), 'log', '--first-parent', '--stdin', '--format=%H %P %cI', *extra],
        input=''.join(f'{line}\n' for line in stdin), capture_output=True, text=True, encoding='utf-8',
        timeout=_GIT_TIMEOUT_S, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        return None
    graph: dict[str, tuple[str, datetime]] = {}
    for line in done.stdout.splitlines():
        sha, *parents, stamp = line.split()
        graph[sha] = (parents[0] if parents else '', datetime.fromisoformat(stamp).astimezone(UTC))
    return graph


__provenance__ = ('original',)

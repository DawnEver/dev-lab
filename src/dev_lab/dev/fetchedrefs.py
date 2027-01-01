"""ORIGIN'S REFS AS LAST FETCHED -- tips, commit times and recent usage read from the remote-tracking refs.

The work queue (:mod:`dev_lab.dev.forgeschedule`), supersession, carry and withdrawal all ask the same
questions of a clone: what is a ref's tip on ``origin``, when was a commit made, and how many core-hours a
ref's recent commits used. Each answer is read from git here, never stored; a read git refuses is empty.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S

__all__ = [
    'commit_times',
    'containing',
    'first_parents',
    'landed_refs',
    'origin_tips',
    'reached',
    'ref_usage',
    'tip_of',
]

#: Where ``git fetch`` keeps origin's branches.
_TRACKING: Final = 'refs/remotes/origin/'


def tip_of(root: Path, ref: str) -> str:
    """*ref*'s tip on ``origin`` as last fetched, ``''`` when it has none."""
    return _git(root, 'rev-parse', '--verify', '-q', f'{_TRACKING}{ref}')


def ref_usage(root: Path, ref: str, used: Mapping[str, float]) -> float:
    """Core-hours *ref*'s recent commits used in the last day (*used* keyed by sha12)."""
    if not used:
        return 0.0
    shas = _git(root, 'rev-list', '-n', '100', f'{_TRACKING}{ref}').split()
    return sum(used.get(sha[:12], 0.0) for sha in shas)


def origin_tips(root: Path) -> dict[str, str]:
    """Every origin branch of *root* -> its tip sha, as last fetched."""
    listed = _git(root, 'for-each-ref', '--format=%(refname) %(objectname)', _TRACKING)
    return {ref.removeprefix(_TRACKING): sha for ref, sha in (line.split(' ') for line in listed.splitlines() if line)}


def commit_times(root: Path, shas: Iterable[str]) -> dict[str, datetime]:
    """The commit time of each of *shas* this clone holds, read in ONE ``git log --no-walk`` (not one per row)."""
    asked = ''.join(f'{sha}\n' for sha in dict.fromkeys(shas))
    if not asked:
        return {}
    done = _door.run([_GIT, '-C', str(root), 'log', '--no-walk=unsorted', '--ignore-missing', '--stdin',
                      '--format=%H %cI'], input=asked, capture_output=True, text=True, encoding='utf-8',
                     timeout=_GIT_TIMEOUT_S, check=False)  # fmt: skip
    rows = (line.split(' ', 1) for line in done.stdout.splitlines() if ' ' in line)
    return {sha: datetime.fromisoformat(stamp).astimezone(UTC) for sha, stamp in rows}


def landed_refs(root: Path, integration: str) -> frozenset[str]:
    """Every origin branch whose tip is on origin's *integration*, that branch itself left out; one git read."""
    return reached(root, f'{_TRACKING}{integration}') - {integration}


def reached(root: Path, *commits: str) -> frozenset[str]:
    """Every origin branch whose tip the history of any of *commits* holds; one git read, none for no commit."""
    asked = [f'--merged={one}' for one in commits]
    listed = _git(root, 'for-each-ref', *asked, '--format=%(refname)', _TRACKING) if asked else ''
    return frozenset(one.removeprefix(_TRACKING) for one in listed.splitlines())


def containing(root: Path, sha: str) -> frozenset[str]:
    """Every origin branch whose history holds commit *sha*, those standing on it too; one git read."""
    listed = _git(root, 'for-each-ref', f'--contains={sha}', '--format=%(refname)', _TRACKING)
    return frozenset(one.removeprefix(_TRACKING) for one in listed.splitlines())


def first_parents(root: Path, tip: str, count: int, *, not_on: str = '') -> list[str]:
    """Up to *count* first-parent predecessors of *tip*, newest first, none on origin's *not_on* (``''``: no stop)."""
    stop = ('--not', f'{_TRACKING}{not_on}') if not_on else ()
    listed = _git(root, 'rev-list', '--first-parent', '-n', str(count + 1), tip, *stop).split()
    return listed[1:] if listed[:1] == [tip] else []


def _git(root: Path, *args: str) -> str:
    done = _door.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                     timeout=_GIT_TIMEOUT_S, check=False)  # fmt: skip
    return done.stdout.strip() if done.returncode == 0 else ''


__provenance__ = ('original',)

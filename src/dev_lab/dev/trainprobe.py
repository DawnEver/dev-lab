"""THE TRAIN'S CONFLICT PROBE: when a member does not merge cleanly, ``git merge-tree`` finds the LARGEST clean set.

v1 #442 item 1 (2026-11-30): "a conflict stops the verb and names the pair and the files; conflict-free subsets are
probed with ``git merge-tree`` and the verb reports the largest clean set." Nothing is checked out or committed to
a branch: every probe is ``git merge-tree --write-tree`` (git >= 2.38) over commits, and a composed subset is
chained through dangling ``commit-tree`` objects that ``git gc`` collects.

:func:`probe` reads each member against the integration (a clash there is the pair ``#N x <integration>``) and each
pair of members, then searches the subsets with no pairwise clash, largest first, keeping the first whose members
COMPOSE cleanly in order (three members can clash only together). :func:`render` is the text the refusal carries.
"""

from __future__ import annotations

import itertools
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

import lab_commons.launch as _door

__all__ = ['EXHAUSTIVE', 'Clash', 'Probe', 'merged_tree', 'probe', 'render']

#: Members up to which every subset is searched; past it, the clean set grows greedily in member order.
EXHAUSTIVE: Final = 12
_GIT: Final = shutil.which('git') or 'git'
#: Seconds one merge-tree or commit-tree may take.
_TIMEOUT_S: Final = 300


def _git(tree: Path, *args: str) -> tuple[int, str]:
    """``(exit code, stdout or else stderr)`` of ``git <args>`` in *tree*, lines kept."""
    done = cast(
        'subprocess.CompletedProcess[str]',
        _door.run([_GIT, *args], cwd=tree, capture_output=True, text=True, encoding='utf-8', errors='replace',
                  check=False, timeout=_TIMEOUT_S),
    )  # fmt: skip
    return done.returncode, done.stdout if done.returncode in {0, 1} and done.stdout else done.stderr


@dataclass(frozen=True)
class Clash:
    """Two sides that do not merge: member *one* and member *two* (``None``: the integration), and the files."""

    one: int
    two: int | None
    files: tuple[str, ...]


@dataclass(frozen=True)
class Probe:
    """The largest set of members that merges cleanly, in member order, and every conflicting pair."""

    clean: tuple[int, ...]
    clashes: tuple[Clash, ...]
    integration: str


def merged_tree(tree: Path, one: str, two: str) -> tuple[str | None, tuple[str, ...]]:
    """``(the merged tree, ())`` when *one* and *two* merge cleanly; ``(None, the conflicted files)`` when not."""
    code, said = _git(tree, 'merge-tree', '--write-tree', '--name-only', '--no-messages', one, two)
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    if code == 0 and lines:
        return lines[0], ()
    files = tuple(dict.fromkeys(lines[1:])) if code == 1 and lines and len(lines[0]) in {40, 64} else ()
    if not files:
        msg = f'git merge-tree {one[:12]} {two[:12]} failed in {tree}: {said.strip()}'
        raise OSError(msg)
    return None, files


def _composes(tree: Path, base: str, heads: Sequence[str]) -> bool:
    """Whether *heads* merge onto *base* one after another with no conflict (dangling commits chain the result)."""
    at = base
    for head in heads:
        merged, _ = merged_tree(tree, at, head)
        if merged is None:
            return False
        code, made = _git(tree, 'commit-tree', merged, '-p', at, '-p', head, '-m', 'train probe')
        if code:
            msg = f'git commit-tree failed in {tree}: {made.strip()}'
            raise OSError(msg)
        at = made.strip()
    return True


def probe(tree: Path, base: str, members: Sequence[tuple[int, str]], *, integration: str) -> Probe:
    """Probe *members* ``(number, head sha)`` against *base* (the integration's commit) and each other."""
    clashes: list[Clash] = []
    for number, head in members:
        if (files := merged_tree(tree, base, head)[1]) != ():
            clashes.append(Clash(number, None, files))
    for (one, first), (two, second) in itertools.combinations(members, 2):
        if (files := merged_tree(tree, first, second)[1]) != ():
            clashes.append(Clash(one, two, files))
    out = {clash.one for clash in clashes if clash.two is None}
    pairs = {frozenset((clash.one, clash.two)) for clash in clashes if clash.two is not None}
    heads = dict(members)
    candidates = [number for number, _ in members if number not in out]

    def fits(chosen: Sequence[int]) -> bool:
        free = all(frozenset(pair) not in pairs for pair in itertools.combinations(chosen, 2))
        return free and _composes(tree, base, [heads[n] for n in chosen])

    clean: tuple[int, ...] = ()
    if len(candidates) <= EXHAUSTIVE:
        sizes = range(len(candidates), 0, -1)
        found = (one for size in sizes for one in itertools.combinations(candidates, size) if fits(one))
        clean = next(found, ())
    else:
        for number in candidates:
            clean = (*clean, number) if fits((*clean, number)) else clean
    return Probe(clean, tuple(clashes), integration)


def render(found: Probe, total: int) -> str:
    """The probe as the refusal says it: the largest clean set, then each conflicting pair with its files."""
    shown = ' '.join(f'#{n}' for n in found.clean) or 'none'
    rows = [f'largest clean set: {shown} ({len(found.clean)} of {total} merge cleanly)']
    for clash in found.clashes:
        other = found.integration if clash.two is None else f'#{clash.two}'
        rows.append(f'  #{clash.one} x {other}: {", ".join(clash.files)}')
    return '\n'.join(rows)

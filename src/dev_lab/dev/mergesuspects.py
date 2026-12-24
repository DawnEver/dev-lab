"""WHICH MERGES CAN HAVE LOST A TEST: one question over a whole branch, before any of them is audited.

A branch may add hundreds of merges, and the three-way audit of one (:mod:`dev_lab.dev.mergeaudit`) reads every test of
four trees. :func:`suspects` asks git once for all of them and leaves the few the audit must judge.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev.mergeaudit import blob_bytes, fetch_missing, git_bytes
from dev_lab.dev.rangebase import merge_bases
from dev_lab.dev.testsource import is_test_file, tests_in

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

__all__ = ['suspects']

#: The seconds one listing may take: a floor, and as much again for each pair of commits it compares.
_LIST_S: Final = 120.0
_LIST_S_PER_PAIR: Final = 3.0


def suspects(root: Path, merges: Sequence[tuple[str, Sequence[str]]], tests: Collection[str]) -> frozenset[str]:
    """The *merges* (sha, its two parents) that can have dropped one of *tests*; every other one cannot.

    A merge drops a test (:func:`~dev_lab.dev.mergeaudit.classify`) both parents hold, or one holds and their base does
    not. One the base holds and the other parent lacks was removed by a commit there, and the merge only follows it.
    Each question is one git process over all merges, so a branch of hundreds costs one judgment for each merge that
    can have lost the test (measured 2026-12-24: 351 merges at 2.4 s each held a landing 14 minutes).
    """
    if not merges or not tests:
        return frozenset()
    pairs = [(parent, sha) for sha, parents in merges for parent in parents]
    defines: dict[str, set[str]] = {}
    gone = dict(zip(pairs, _left_out(root, pairs, tests, defines), strict=True))
    found: set[str] = set()
    asked: list[tuple[str, str, str, set[str]]] = []
    for sha, (ours, theirs) in merges:
        mine, other = gone[ours, sha], gone[theirs, sha]
        if mine & other:
            found.add(sha)
            continue
        for lacking, names in ((theirs, mine), (ours, other)):
            if names:
                asked += [(sha, base, lacking, names) for base in merge_bases(root, ours, theirs)]
    before = _left_out(root, [(base, lacking) for _, base, lacking, _ in asked], tests, defines)
    return frozenset(found | {sha for (sha, *_, names), held in zip(asked, before, strict=True) if names - held})


def _left_out(
    root: Path, pairs: Sequence[tuple[str, str]], tests: Collection[str], defines: dict[str, set[str]]
) -> list[set[str]]:
    """For each (one, other) commit of *pairs*: which of *tests* the files *one* holds and *other* does not define.

    *defines* keeps which of them each blob read so far defines.
    """
    if not pairs:
        return []
    out = git_bytes(root, 'diff-tree', '--stdin', '--always', '-r', '-z', '--no-renames', '--', '*.py', '*.rs',
               data=''.join(f'{other} {one}\n' for one, other in pairs).encode(),
               timeout=_LIST_S + _LIST_S_PER_PAIR * len(pairs))  # fmt: skip
    sides: list[tuple[set[str], set[str]]] = []  # the blobs only the one holds, and those only the other
    paths: dict[str, str] = {}
    fields = iter(out.decode('utf-8', 'surrogateescape').split('\0'))
    for field_ in fields:
        if field_.startswith(':'):  # `:<old mode> <new mode> <old oid> <new oid> <status>`, then the path
            old_mode, new_mode, old, new, _ = field_[1:].split()
            if not is_test_file(path := next(fields)):
                continue
            for mode, oid, side in ((old_mode, old, 0), (new_mode, new, 1)):
                if mode.startswith(('100', '120')):  # 000000: the file is not there on that side
                    sides[-1][side].add(oid)
                    paths[oid] = path
        elif field_.strip():  # `--always`: every pair says its commit, a pair without a difference too
            sides.append((set(), set()))
    unread = paths.keys() - defines.keys()
    fetch_missing(root, 'the landing', sorted({one for pair in pairs for one in pair}), unread)
    words = [re.split(r'::|\.', test)[-1].encode() for test in tests]
    for oid, source in blob_bytes(root, unread).items():
        named = any(word in source for word in words)
        defines[oid] = {name for name, _ in tests_in(paths[oid], source)} & set(tests) if named else set()

    def defined(blobs: Collection[str]) -> set[str]:
        return {name for oid in blobs for name in defines[oid]}

    return [defined(one) - defined(other) for one, other in sides]


# ORIGINAL: 2026-12-24, the merges of a landing that can have lost a test
__provenance__ = ('original',)

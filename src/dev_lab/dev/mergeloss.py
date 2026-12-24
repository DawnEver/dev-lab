"""A LANDING LOSES NO TEST TO AN UNDECLARED MERGE: the merges a PR adds, asked once more when it lands.

The commit-msg audit (:mod:`dev_lab.dev.mergeaudit`) judges a merge where it is made. A hook that is dead or older than
the rule lets one through, and the trunk then loses the test: two sync merges of one branch dropped five reviewed Rust
tests that way (measured 2026-12-22). So the landing compares the trunk's tests with the merge RESULT's, and looks for
the merge that dropped each one missing.

* A test an ordinary commit removed is that commit's decision, which the review reads: it holds nothing.
* A test a merge dropped (:data:`~dev_lab.dev.mergeaudit.LOST`, by the audit's own three-way rule) holds the landing
  until a commit of the branch names it: ``Merge-Audit: LOST <test> -- <reason>``. A merge message cannot be amended,
  so an ordinary commit's trailer counts as well as the merge's own.

THE MERGE DECISION AND BREAK-GLASS BOTH HOLD ON IT (user ruling toolchain D269, added to the list of D172 and D177). A
history the audit cannot read is no lost test: break-glass says so and lands, the merge decision waits.
A lane asks it alone, before it hands its branch back: ``python -m dev_lab.dev.mergeloss``.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.mergeaudit import LOST, TRAILER, Read, audit, losses_named, rows_of, suspects
from dev_lab.dev.mergeresolution import merges_added, messages_added
from dev_lab.dev.testsource import MergeAuditError
from dev_lab.dev.trialmerge import trial

if TYPE_CHECKING:
    from collections.abc import Sequence


__all__ = ['Loss', 'landing_losses', 'main', 'said', 'undeclared_losses']

_PARENTS: Final = 2
#: The ``<path>::`` an audit puts before a name two files define; one landing's audits need not agree on it.
_PATH: Final = re.compile(r'^\S+\.(?:py|rs)::')


@dataclass(frozen=True, order=True)
class Loss:
    """One test the trunk has, the merge result lacks, and *merge* dropped without naming it."""

    test: str
    merge: str

    def text(self) -> str:
        """The loss and its two exits, in one line."""
        return (
            f'test {self.test} vanished in merge {self.merge[:12]}: name the test that covers it now, in a pushed '
            f'commit whose message says `{TRAILER}: {LOST} {self.test} -- <the covering test, or why none is needed>`, '
            f'or restore it'
        )


def undeclared_losses(root: Path, base: str, head: str, merged: str, *, roots: Sequence[str]) -> tuple[Loss, ...]:
    """Every :class:`Loss` of landing *head* on *base* as the tree *merged*; the merges are read only when one is gone.

    Raises:
        MergeAuditError: git could not be read.

    """
    if not roots:
        return ()
    read = Read()
    before, after = (
        {name for _, name, _ in rows} for rows in rows_of(root, head, (base, merged), roots=roots, read=read)
    )
    named = {_bare(test) for message in messages_added(root, base, head) for test in losses_named(message)}
    if not (gone := before - after - named):
        return ()
    found = {}
    merges = [(sha, parents) for sha, parents, _ in merges_added(root, base, head) if len(parents) == _PARENTS]
    able = suspects(root, merges, gone)
    for sha, _ in merges:
        if sha not in able:
            continue
        for one in audit(root, sha, roots=roots, read=read):
            if one.kind == LOST and (test := _bare(one.test)) in gone:
                found[test] = Loss(test, sha)  # the last merge that dropped it is the one to repair
    return tuple(sorted(found.values()))


def landing_losses(
    root: Path, base: str, head: str, *, roots: Sequence[str] | None = None
) -> tuple[tuple[str, ...], str]:
    """``(one line per test landing *head* on *base* loses, why the audit could not read)``; one of the two is empty.

    *roots* are *root*'s declared test roots unless given. Never raises: an unreadable history is no lost test.
    """
    try:
        roots = load_policy(root).test_roots if roots is None else roots
        lost = undeclared_losses(root, base, head, trial(root, base, head).tree, roots=roots)
    except (MergeAuditError, ValueError, OSError) as error:
        return (), f'the merges of {head[:12]} cannot be audited: {error}'
    return tuple(one.text() for one in lost), ''


def said(root: Path, base: str, head: str, *, roots: Sequence[str] | None = None) -> tuple[str, ...]:
    """:func:`landing_losses` as the lines the merge decision waits on: an audit it could not read holds it too."""
    lost, unread = landing_losses(root, base, head, roots=roots)
    return (*lost, unread) if unread else lost


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.mergeloss [<head>] [--base <ref>]``: ask this one wall alone, before a hand-back.

    Exit 0 when landing the head on the base loses no test unnamed, 1 when it does, 2 when it could not be read.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.mergeloss', description=main.__doc__)
    parser.add_argument('head', nargs='?', default='HEAD', help='the commit to land (HEAD)')
    parser.add_argument('--base', default='', help='what it lands on (the integration branch of origin)')
    args = parser.parse_args(argv)
    root = Path.cwd()
    base = args.base or f'refs/remotes/origin/{load_policy(root).integration}'
    lost, unread = landing_losses(root, base, args.head)
    for line in (*lost, unread):
        if line:
            emit(line, err=True)
    if not lost and not unread:
        emit(f'{args.head} on {base} loses no test unnamed')
    return 1 if lost else 2 if unread else 0


def _bare(test: str) -> str:
    return _PATH.sub('', test)


# ORIGINAL: 2026-12-22, the landing's re-audit of the merges a pull request adds
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main())

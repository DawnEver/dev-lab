"""CJK-REMOVAL: the one edit of a published memory entry that memory-adds admits (D195).

An entry carrying CJK is fixed in place when the new text holds no CJK and, line by line, every removed line held
CJK and survives -- minus its CJK, characters in order -- in its paired new line, so a gloss may stand where the CJK
was. A dropped line, a changed line with no CJK, or CJK left behind is not this edit.
"""

from __future__ import annotations

import difflib

from dev_lab.dev.memoryentry import lf
from dev_lab.dev.translations import find_cjk

__provenance__ = ('original',)

__all__ = ['only_cjk_removed']


def _keeps(was: str, now: str) -> bool:
    """*was* minus its CJK is a character subsequence of *now*, and *was* held CJK to remove."""
    if not find_cjk(was):
        return False
    rest = iter(now)
    return all(char in rest for char in was if not find_cjk(char))


def only_cjk_removed(old: str, new: str) -> bool:
    """*new* holds no CJK and each removed line of *old* is a CJK line kept, minus its CJK, in *new*."""
    if find_cjk(new) or not find_cjk(old):
        return False
    before, after = lf(old).splitlines(), lf(new).splitlines()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag in {'delete', 'replace'} and not (
            i2 - i1 <= j2 - j1 and all(_keeps(before[i], after[j1 + i - i1]) for i in range(i1, i2))
        ):
            return False
    return True

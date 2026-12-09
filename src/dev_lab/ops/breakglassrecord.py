"""What a break-glass merge says on its PR: ``merged`` only once the target branch holds the head.

A consumer repo's forge thread once carried 25 ``BREAK-GLASS merge ... merged`` comments for heads its integration
branch never held (2026-12-02): the server posted the comment BEFORE asking the merge, and a merge the forge then
refused (a conflict with the base) or that failed left the claim standing. The rule since: the merge is asked
first, the target branch is RE-READ on the forge, and the comment says ``merged`` only when
``git merge-base --is-ancestor <head> <branch>`` holds there -- otherwise ``NOT MERGED`` with its cause
(:func:`judged`). :data:`CLAIM` is the one reading of a ``merged`` comment, so ``forge breakglass audit``
(:mod:`dev_lab.dev.breakglassaudit`) finds every earlier claim its target does not hold.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final

__all__ = ['CLAIM', 'judged', 'merged_text', 'not_merged_text']

_PREFIX: Final = 'BREAK-GLASS merge'

#: A comment claiming a break-glass merge landed (``merged``, ``merged red (...)``, ``merged untested``): its wave,
#: the head (abbreviated) and the target branch. A ``NOT MERGED`` comment never matches.
CLAIM: Final = re.compile(
    rf'^{_PREFIX} \(wave (?P<wave>[^)\s]+)\) of (?P<head>[0-9a-f]{{7,40}}) into (?P<target>[^,\s]+), merged',
    re.MULTILINE,
)


def _intro(wave: str, head: str, target: str) -> str:
    return f'{_PREFIX} (wave {wave}) of {head[:12]} into {target}'


def merged_text(wave: str, head: str, target: str, tip: str, *, label: str, reason: str, tests: str) -> str:
    """The comment of a merge whose *head* the re-read *target* holds at *tip*; *label* is ``merged ...``."""
    return f'{_intro(wave, head, target)}, {label} ({target} at {tip[:12]}). Reason: {reason}. Tests: {tests}'


def not_merged_text(wave: str, head: str, target: str, cause: str) -> str:
    """The comment of a merge the *target* branch does not hold: NOT MERGED, and its *cause*."""
    return f'{_intro(wave, head, target)} NOT MERGED: {cause}'


def judged(contains: Callable[[str, str], tuple[str, bool]], target: str, head: str,
           failed: BaseException | None) -> tuple[str, str]:  # fmt: skip
    """``(tip, cause)``: *target*'s tip as re-read by *contains*, and ``''`` when it holds *head*, else why not.

    The ref is the judge, never the merge call's answer: a merge that *failed* yet landed is merged, and one the
    forge answered yet *target* does not hold is NOT MERGED. A ref that cannot be re-read confirms nothing.
    """
    try:
        tip, held = contains(target, head)
    except OSError as unread:
        why = f'{target} could not be re-read to confirm it ({_first(unread)})'
        return '', f'{_first(failed)}; {why}' if failed is not None else why
    if held:
        return tip, ''
    if failed is not None:
        return tip, _first(failed)
    return tip, f'the forge answered the merge, but {target} at {tip[:12]} does not hold {head[:12]}'


def _first(error: BaseException) -> str:
    said = str(error).strip()
    return said.splitlines()[0] if said else type(error).__name__

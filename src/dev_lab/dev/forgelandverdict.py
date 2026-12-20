"""THE VERDICT-LINE GRAMMAR: ``FIRST-REVIEW: <word>`` anywhere in a line, or a line opening with ``LAND``.

No landing door REQUIRES such a line (user rulings D173, D177): the judge's review decides a landing, and a
break-glass wave lands a head on its parts. What still reads the grammar: the push rule that waits while a LAND
stands at the remote head (:mod:`dev_lab.dev.landwait`), ``task next``'s open-FIX line (:mod:`dev_lab.dev.openfix`)
and the walls reader, for which a verdict line is review data, never a rule line (:func:`is_verdict_line`). A line
may cite a PR (``#N``) and a head sha (:func:`verdicts`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

__all__ = ['LAND_WORD', 'Verdict', 'is_verdict_line', 'verdicts']

#: The verdict word a PR lands on; a bare ``LAND`` line says it too.
LAND_WORD: Final = 'land'
_FIRST: Final = re.compile(r'FIRST-REVIEW:\s*([a-z-]+)')
_LAND: Final = re.compile(r'^\W*LAND\b')
_CITED: Final = re.compile(r'#(\d+)')
_SHA: Final = re.compile(r'\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b')


def is_verdict_line(line: str) -> bool:
    """Whether *line* is a reviewer's verdict line in the family's verdict grammar, whatever its word."""
    return bool(_FIRST.search(line) or _LAND.match(line))


@dataclass(frozen=True)
class Verdict:
    """One verdict line: its word, the comment id it came in (forge-wide ascending), its thread, cited PR and sha."""

    word: str
    order: int
    thread: int
    cited: int = 0
    sha: str = ''


def verdicts(body: str, *, thread: int, order: int) -> list[Verdict]:
    """Every verdict line of one comment *body* posted on *thread*, in reading order."""
    found: list[Verdict] = []
    for line in body.splitlines():
        words = _FIRST.findall(line) or ([LAND_WORD] if _LAND.match(line) else [])
        if not words:
            continue
        cited = _CITED.search(line)
        sha = _SHA.search(line.replace('FIRST-REVIEW:', ''))
        found.extend(
            Verdict(word, order, thread, int(cited.group(1)) if cited else 0, sha.group(0) if sha else '')
            for word in words
        )
    return found


# ORIGINAL: 2026-12-07, a LAND cited on a merged task PR's dead number missed for 1h35m (resolve by head, not number)
__provenance__ = ('original',)

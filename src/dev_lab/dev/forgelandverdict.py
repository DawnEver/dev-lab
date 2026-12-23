"""THE VERDICT-LINE GRAMMAR: ``FIRST-REVIEW: <word>`` anywhere in a line, or a line opening with ``LAND``.

No landing door REQUIRES such a line (user rulings D173, D177): the judge's review decides a landing, and a break-glass
wave lands a head on its parts. What still reads the grammar: the walls reader, for which a verdict line is review data,
never a rule line (:func:`is_verdict_line`).
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ['is_verdict_line']

_FIRST: Final = re.compile(r'FIRST-REVIEW:\s*([a-z-]+)')
_LAND: Final = re.compile(r'^\W*LAND\b')


def is_verdict_line(line: str) -> bool:
    """Whether *line* is a reviewer's verdict line in the family's verdict grammar, whatever its word."""
    return bool(_FIRST.search(line) or _LAND.match(line))


# ORIGINAL: 2026-12-07, a LAND cited on a merged task PR's dead number missed for 1h35m (resolve by head, not number)
__provenance__ = ('original',)

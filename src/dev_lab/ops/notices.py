"""ONE COMMENT PER (PR, HEAD, CAUSE): the break-glass host's record of what it has already said on a PR.

The tick runs every few minutes; a PR it cannot land (a merge the forge keeps refusing, a gate auto-land waits on)
was told so on EVERY tick -- #1724 carried a ``NOT MERGED`` comment each 5 minutes. A comment now goes only when its
:func:`cause_key` is :meth:`Notices.fresh`. A cause is compared with its shas masked, so a moved integration tip is
the same cause; a new head is a new key. The record is one JSON file under the role's state, written atomically.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Final, cast

__all__ = ['Notices', 'cause_key']

_SHAS: Final = re.compile(r'\b[0-9a-f]{7,40}\b')


def cause_key(repo: str, pr: int, head: str, cause: str) -> str:
    """The key of one notice: *repo*, *pr*, the full *head* and *cause* with every sha in it masked."""
    return f'{repo}#{pr}@{head}:{_SHAS.sub("<sha>", cause)}'


class Notices:
    """The keys already said, kept in the JSON file *path*."""

    def __init__(self, path: Path) -> None:
        """Read nothing yet: every :meth:`fresh` re-reads, so concurrent ticks see each other's notices."""
        self.path = path

    def _said(self) -> list[str]:
        try:
            found: object = json.loads(self.path.read_text(encoding='utf-8'))
        except OSError, ValueError:
            return []
        return [str(one) for one in cast('list[object]', found)] if isinstance(found, list) else []

    def fresh(self, key: str) -> bool:
        """Whether *key* was never said; it is recorded as said either way."""
        said = self._said()
        if key in said:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=self.path.parent, prefix='.notices-')
        with os.fdopen(handle, 'w', encoding='utf-8') as out:
            json.dump([*said, key], out)
        Path(temp).replace(self.path)
        return True


# ORIGINAL: 2026-12-07, #1724 carried a NOT MERGED comment every 5 minutes: one comment per (PR, head, cause)
__provenance__ = ('original',)

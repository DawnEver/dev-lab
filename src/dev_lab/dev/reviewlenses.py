"""THE FAMILY REVIEW LENSES (D445 (6)): the table a first-review verdict's ``--missed-lens`` is checked against.

The table is data beside this module (``review_lenses.toml``); ``forge review lenses`` prints it. A verdict names
the lens its reviewer realizes it missed -- a table lens's name, or ``NEW LENS: <question> -- taught by #N``
(:func:`missed_lens`) -- and ``forge review lenses --new`` (:mod:`dev_lab.dev.forgefirstreview_cli`) collects
every NEW LENS line from the verdict comments for the owner to adopt into the table. A consumer's own lenses stay
in its docs-src/review.md.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

__all__ = ['TABLE', 'Lens', 'lenses', 'missed_lens', 'new_lens']

#: The lens table, beside this module.
TABLE: Final = Path(__file__).with_name('review_lenses.toml')

_NEW: Final = re.compile(r'^NEW LENS: (?P<question>.+?) -- taught by #(?P<issue>\d+)$')


@dataclass(frozen=True)
class Lens:
    """One family lens: its *name* (what ``--missed-lens`` says) and the *question* it asks."""

    name: str
    question: str


@cache
def lenses() -> tuple[Lens, ...]:
    """The family lens table, in its file's order."""
    rows = tomllib.loads(TABLE.read_text(encoding='utf-8'))['lens']
    return tuple(Lens(row['name'], row['question']) for row in rows)


def new_lens(text: str) -> tuple[str, int] | None:
    """``(question, teaching issue)`` of a ``NEW LENS: <question> -- taught by #N`` line, else ``None``."""
    found = _NEW.match(text.strip())
    return (found['question'], int(found['issue'])) if found else None


def missed_lens(text: str) -> str:
    """*text* as a verdict's missed lens: a table lens's name or a NEW LENS line; anything else raises ValueError."""
    said = text.strip()
    if said in {one.name for one in lenses()} or new_lens(said):
        return said
    msg = (
        f'--missed-lens {said!r} is neither a family lens nor a NEW LENS line: name one that '
        '`python -m dev_lab.dev.forge review lenses` prints, or say "NEW LENS: <question> -- taught by #N"'
    )
    raise ValueError(msg)


# ORIGINAL: the family review lens table, read by the verdict door (D445 (6))
__provenance__ = ('original',)

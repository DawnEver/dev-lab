"""THE FAMILY REVIEW LENSES (D445 (6), carried by the judge since D171): the questions the judge reads a PR through.

The table is data beside this module (``review_lenses.toml``); ``forge review lenses`` prints it. The judge
(:mod:`dev_lab.dev.forgereview_bundle`) is handed every lens in its prompt (:func:`judge_payload`), beside the
family principles. When a later finding or defect shows a lens the judge MISSED, ``forge review missed``
(:mod:`dev_lab.dev.judgelenses`) records it -- a table lens's name, or ``NEW LENS: <question> -- taught by #N``
(:func:`missed_lens`) -- and the judge's next prompt carries every recorded miss first (user ruling D171: "it
should also carry the various review lenses, and learn from the lenses it missed", user, translated); ``forge
review lenses --new`` collects the NEW LENS lines for the owner to adopt into the table. A consumer's own lenses
stay in its docs-src/review.md.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev.principles import payload

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ['MISSED', 'TABLE', 'Lens', 'judge_payload', 'lenses', 'missed_lens', 'new_lens']

#: The lens table, beside this module.
TABLE: Final = Path(__file__).with_name('review_lenses.toml')

#: What a lens the judge missed before says in its prompt, after its question.
MISSED: Final = 'The judge MISSED this lens on an earlier PR: read the change through it first.'

_NEW: Final = re.compile(r'^NEW LENS: (?P<question>.+?) -- taught by #(?P<issue>\d+)$')


@dataclass(frozen=True)
class Lens:
    """One family lens: its *name* (what ``forge review missed --lens`` says) and the *question* it asks."""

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
        f'--lens {said!r} is neither a family lens nor a NEW LENS line: name one that '
        '`python -m dev_lab.dev.forge review lenses` prints, or say "NEW LENS: <question> -- taught by #N"'
    )
    raise ValueError(msg)


def judge_payload(taught: Sequence[str] = ()) -> dict[str, list[dict[str, Any]]]:
    """The judge's principles payload: the family principles, then every lens -- the *taught* misses first.

    *taught* is the missed lenses recorded (:func:`dev_lab.dev.judgelenses.taught`), each a table lens's name or a
    NEW LENS line; each row is principle-shaped (``id``, ``name``, ``statement``) so the review method renders it.
    """
    missed = [one for one in dict.fromkeys(taught) if one]
    table = {one.name: one for one in lenses()}
    rows: list[dict[str, Any]] = []
    for at, said in enumerate(missed, 1):
        if said in table:
            rows.append({'id': f'lens/{said}', 'name': said, 'statement': f'{table[said].question} {MISSED}'})
        elif (found := new_lens(said)) is not None:
            rows.append(
                {'id': f'lens/new-{at}', 'name': f'new lens (#{found[1]})', 'statement': f'{found[0]} {MISSED}'}
            )
    rows += [{'id': f'lens/{one.name}', 'name': one.name, 'statement': one.question}
             for one in table.values() if one.name not in missed]  # fmt: skip
    return {'principles': [*payload()['principles'], *rows]}


# ORIGINAL: the family review lens table (D445 (6)), carried by the judge's prompt (D171)
__provenance__ = ('original',)

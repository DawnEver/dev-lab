"""``forge review missed|lenses``: the judge learns from the lenses it missed (user ruling D171).

"it should also carry the various review lenses, and learn from the lenses it missed" (user, translated): the
judge (:mod:`dev_lab.dev.forgereview_bundle`) carries the family review lenses (:mod:`dev_lab.dev.reviewlenses`) in
its prompt, and learns from the ones it missed -- the loop the
retired seat first review ran with its verdict's missed lens, moved to the judge:

* ``missed <pr> --lens "<lens | NEW LENS: q -- taught by #N>" --shown-by "<ref>"`` -- a later finding or defect
  (*ref*: an issue, a backlog row, a sha) shows the judge missed *lens* on PR *pr*: recorded on that PR as ONE
  comment per lens (:func:`record_missed`, idempotent);
* every judge run reads the misses recorded in the last :data:`WINDOW_DAYS` days (:func:`taught`), and its prompt
  carries each first (:func:`dev_lab.dev.reviewlenses.judge_payload`). Where the forge vets authors (GitHub) a NEW
  LENS's free text is never fed to the judge -- only a table lens's name is -- so no comment writes its prompt;
* ``lenses [--new]`` -- the family lens table; ``--new`` lists every recorded NEW LENS line for the owner to adopt
  into ``review_lenses.toml``.
"""

from __future__ import annotations

import argparse
import hashlib
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import Marker, comment_upsert, marker, pages
from dev_lab.dev.reviewlenses import lenses, missed_lens, new_lens

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.forgework import Client

__all__ = ['VERBS', 'WINDOW_DAYS', 'main', 'record_missed', 'taught']

#: The ``forge review`` verbs this module answers.
VERBS: Final = frozenset({'missed', 'lenses'})
#: How far back the judge reads recorded misses: an older one should have been adopted into the table by then.
WINDOW_DAYS: Final = 90

_LENS: Final = re.compile(r'^- missed lens: (?P<lens>.+)$', re.MULTILINE)


def record_missed(client: Client, number: int, *, lens: str, shown_by: str) -> str:
    """Record on PR *number* that the judge missed *lens*, as *shown_by* shows; the line said."""
    said = missed_lens(lens)
    if not shown_by.strip():
        msg = f'#{number}: a missed lens names what showed it: --shown-by "<#issue | B<n> | sha>"'
        raise ValueError(msg)
    key = said if new_lens(said) is None else f'new:{hashlib.sha256(said.encode()).hexdigest()[:12]}'
    text = '\n'.join((
        f'The judge missed a review lens on #{number} (D171): its next prompts carry it first.', '',
        f'- missed lens: {said}', f'- shown by: {shown_by.strip()}',
    ))  # fmt: skip
    state, _ = comment_upsert(client, number, kind=Marker.JUDGE_MISSED_LENS, key=key, text=text)
    return f'#{number}: missed lens {said!r} {state}'


def _recorded(client: Client, now: datetime | None = None) -> list[str]:
    since = ((now or datetime.now(UTC)) - timedelta(days=WINDOW_DAYS)).strftime('%Y-%m-%dT%H:%M:%SZ')
    tag = marker(Marker.JUDGE_MISSED_LENS, ' ').removesuffix(' -->').rstrip()
    rows = pages(client, f'{client.repo}/issues/comments', {'since': since}, bound=None)
    return [m['lens'].strip() for row in rows if tag in str(row.get('body') or '')
            for m in _LENS.finditer(str(row.get('body') or ''))]  # fmt: skip


def taught(client: Client, now: datetime | None = None) -> tuple[str, ...]:
    """The lenses recorded missed in the last :data:`WINDOW_DAYS` days, newest first, each once.

    Where the forge vets authors only a table lens's name counts: a NEW LENS's free text never reaches the prompt.
    """
    names = {one.name for one in lenses()}
    found = [one for one in reversed(_recorded(client, now))
             if one in names or (new_lens(one) and not client.backend.vets_authors)]  # fmt: skip
    return tuple(dict.fromkeys(found))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge review', description='the judge learns its missed lenses')
    verbs = parser.add_subparsers(dest='verb', required=True)
    miss = verbs.add_parser('missed', help='record a review lens the judge missed on a PR')
    miss.add_argument('pr', type=int)
    miss.add_argument('--lens', required=True, help='the family lens missed, or "NEW LENS: <q> -- taught by #N"')
    miss.add_argument('--shown-by', required=True, help='the later finding or defect that showed it')
    table = verbs.add_parser('lenses', help='print the family review lens table')
    table.add_argument('--new', action='store_true', help='list the recorded NEW LENS lines to adopt')
    return parser


def main(argv: Sequence[str] | None = None, *, client: Client | None = None, cwd: Path | None = None) -> int:
    """``forge review missed|lenses``. Exit 0 done, 2 refused."""
    args = _parser().parse_args(argv)
    try:
        origin = client or client_for(Path.cwd() if cwd is None else cwd)
        if args.verb == 'missed':
            emit(f'[review] {record_missed(origin, args.pr, lens=args.lens, shown_by=args.shown_by)}')
        elif args.new:
            for one in dict.fromkeys(_recorded(origin)):
                if taught_by := new_lens(one):
                    emit(f'{taught_by[0]} -- taught by #{taught_by[1]}')
        else:
            for one in lenses():
                emit(f'{one.name}: {one.question}')
    except (ValueError, ForgeCallFailed) as e:
        emit(f'[review] refused: {e}', err=True)
        return 2
    return 0


# ORIGINAL: D171, the judge's missed-lens loop (moved from the seat first review's verdict)
__provenance__ = ('original',)

"""``forge review verdict|override|queue|lenses``: the seat first review's doors (:mod:`dev_lab.dev.forgefirstreview`).

* ``verdict <pr> --approve | --changes "<findings>" --missed-lens "<lens | NEW LENS: q -- taught by #N>"`` -- the
  session's seat (:func:`dev_lab.dev.taskauthority.seat`) posts its verdict on the PR's head.
* ``override <pr> --seat S --reason R`` -- the integrator (the session or task holding the
  integrator role, :func:`dev_lab.dev.hpcaccount.session.holder`) answers seat S's standing changes verdict,
  recorded on the PR.
* ``queue`` -- every open PR with its first-review approvals and any standing changes: a reading aid, never a need.
* ``lenses [--new]`` -- the family lens table (:mod:`dev_lab.dev.reviewlenses`); ``--new`` collects every NEW LENS
  line the verdict comments carry, for the owner to adopt into the table.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefirstreview import (
    FirstReviewRefused,
    approvals,
    override,
    post_verdict,
    standing_changes,
    verdicts,
)
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.hpcaccount.session import holder
from dev_lab.dev.reviewlenses import lenses, new_lens
from dev_lab.dev.taskauthority import seat

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.forgework import Client

__all__ = ['VERBS', 'main']

#: The ``forge review`` verbs this module answers.
VERBS: Final = frozenset({'verdict', 'override', 'queue', 'lenses'})


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge review', description="the seat first review's doors")
    verbs = parser.add_subparsers(dest='verb', required=True)
    giving = verbs.add_parser('verdict', help="post this seat's first-review verdict on a PR's head")
    giving.add_argument('pr', type=int)
    said = giving.add_mutually_exclusive_group(required=True)
    said.add_argument('--approve', action='store_true', help='the head may land as far as this seat reads it')
    said.add_argument('--changes', metavar='FINDINGS', help='what must change before this seat approves')
    giving.add_argument(
        '--missed-lens', required=True, help='the family lens this review missed, or "NEW LENS: <q> -- taught by #N"'
    )
    over = verbs.add_parser('override', help="the integrator answers a seat's standing changes verdict, with a reason")
    over.add_argument('pr', type=int)
    over.add_argument('--seat', required=True, help='the seat whose changes verdict is overridden')
    over.add_argument('--reason', required=True, help='why, recorded on the PR')
    verbs.add_parser('queue', help='open PRs with their first-review approvals and standing changes')
    table = verbs.add_parser('lenses', help='print the family review lens table')
    table.add_argument('--new', action='store_true', help='collect the NEW LENS lines from the verdict comments')
    return parser


def _queue(client: Client) -> None:
    for pull in pr_list(client):
        standing = [one.seat for one in standing_changes(client, pull.number)]
        approved = approvals(client, pull)
        changes = f'; changes stand: {", ".join(standing)}' if standing else ''
        emit(f'#{pull.number} {pull.head_sha[:12]} {pull.title}: {len(approved)} approve{changes}')


def _lenses(client: Client, *, new: bool) -> None:
    if not new:
        for one in lenses():
            emit(f'{one.name}: {one.question}')
        return
    for pull in pr_list(client, state='all'):
        for one in verdicts(client, pull.number):
            if taught := new_lens(one.missed):
                emit(f'#{pull.number} seat {one.seat}: {taught[0]} -- taught by #{taught[1]}')


def main(argv: Sequence[str] | None = None, *, client: Client | None = None, cwd: Path | None = None) -> int:
    """``forge review verdict|override|queue|lenses``. Exit 0 done, 2 refused."""
    args = _parser().parse_args(argv)
    try:
        origin = client or client_for(Path.cwd() if cwd is None else cwd)
        if args.verb == 'queue':
            _queue(origin)
        elif args.verb == 'lenses':
            _lenses(origin, new=args.new)
        elif args.verb == 'verdict':
            emit(f'[review] {post_verdict(origin, origin.pr_view(args.pr), seat=seat()[0], approve=args.approve,
                                          findings=args.changes or "", missed=args.missed_lens)}')  # fmt: skip
        else:
            emit(f'[review] {override(origin, origin.pr_view(args.pr), seat=args.seat, reason=args.reason,
                                      by=holder())}')  # fmt: skip
    except (FirstReviewRefused, ForgeCallFailed) as e:
        emit(f'[review] refused: {e}', err=True)
        return 2
    return 0


# ORIGINAL: forge review verdict|override|queue|lenses (D441/D442/D445)
__provenance__ = ('original',)

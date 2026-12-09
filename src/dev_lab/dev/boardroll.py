"""THE BOARD ROLLS OVER: ``python -m dev_lab.dev.boardroll [--repo <checkout>] [--at N] [--apply]``.

Measured 2026-12-07 (v1 #705): the D410 board passed 1000 comments a second time, and no mechanism retired it. A
thread that long is unreadable and every listing of it pages for minutes. The board is found BY ITS LABEL
(:data:`BOARD`), never by number, so a rollover moves only the label:

1. the ONE open issue labeled :data:`BOARD` holds more than *at* comments (default :data:`AT`);
2. a successor is opened -- the same title plus ``(continued)``, a body that links the predecessor, carries its
   standing body, and ends in :func:`marker` (which names the predecessor);
3. RACE-SAFE: after creating, every open issue carrying the marker is re-read and the LOWEST number wins; a loser
   closes its own as a duplicate of the winner, so two hosts racing leave one successor. A run interrupted midway
   finds the marked successor and finishes the remaining steps (each step is skipped once already done);
4. the label moves: put on the successor, taken off the predecessor;
5. the predecessor gets a final ``continued at #N`` comment and is locked.

SCHEDULED: :func:`tick` runs in the detached SessionStart reclaim's origin phase (:mod:`dev_lab.dev.reclaimrun`),
the one periodic run alive on every box where a session starts (no supervisor host needed). Without ``--apply`` the
door only says what it would do.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

from dev_lab.dev.forgelabels import add_label, remove_label

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, Issue

__all__ = ['AT', 'BOARD', 'SUFFIX', 'comment_count', 'main', 'marker', 'roll', 'tick']

#: The label whose ONE open issue is the board (D410).
BOARD: Final = 'board'
#: Comments past which the board rolls over.
AT: Final = 1000
#: What a successor's title adds to its predecessor's.
SUFFIX: Final = ' (continued)'
_CONTINUED: Final = 'continued at #'


def marker(predecessor: int) -> str:
    """The last line of a successor's body, naming its predecessor: what makes a rollover findable and race-safe."""
    return f'<!-- dev_lab.dev.boardroll successor-of #{predecessor} -->'


def comment_count(client: Client, number: int) -> int:
    """How many comments issue *number* holds, as the forge counts them (both forges answer ``comments``)."""
    found = client.call('GET', f'{client.repo}/issues/{number}')
    return int(cast('dict[str, int]', found).get('comments', 0)) if isinstance(found, dict) else 0


def _successors(client: Client, predecessor: int) -> list[Issue]:
    tag = marker(predecessor)
    return sorted(
        (one for one in client.issue_list(state='open', limit=50) if tag in one.body), key=lambda one: one.number
    )


def _body(old: Issue) -> str:
    return f'Continues #{old.number} ({old.url}), which passed its comment limit.\n\n{old.body.strip()}\n\n'


def roll(client: Client, *, at: int = AT, apply: bool = False) -> tuple[str, ...]:
    """Roll the board over when it holds more than *at* comments; each line says what was (or would be) done."""
    boards = client.issue_list(state='open', limit=50, labels=(BOARD,))
    if len(boards) != 1:
        held = ', '.join(f'#{one.number}' for one in boards) or 'none'
        return (
            (
                f'board: {len(boards)} open issues carry `{BOARD}` ({held}); it names ONE. '
                f'Door: forge issue label <N> --add {BOARD} / --remove {BOARD}'
            ),
        )
    old = boards[0]
    count = comment_count(client, old.number)
    if count <= at:
        return ()
    if not apply:
        return (f'board #{old.number}: {count} comments > {at}; rolls over with --apply',)
    lines = [f'board #{old.number}: {count} comments > {at}']
    if not _successors(client, old.number):
        title = old.title if old.title.endswith(SUFFIX) else old.title + SUFFIX
        made = client.issue_create(title, _body(old) + marker(old.number))
        lines.append(f'opened   #{made.number}')
    found = _successors(client, old.number)
    if not found:
        return (*lines, f'FAILED   no successor of #{old.number} reads back')
    new, *losers = found
    for loser in losers:
        client.issue_comment(loser.number, f'Duplicate successor; the board continues at #{new.number}.')
        client.issue_close(loser.number)
        lines.append(f'closed   #{loser.number} (duplicate of #{new.number})')
    if BOARD not in new.labels:
        add_label(client, new.number, BOARD)
        lines.append(f'labeled  #{new.number} {BOARD}')
    remove_label(client, old.number, BOARD)
    lines.append(f'unlabeled #{old.number}')
    client.issue_comment(old.number, f'This board is full; it is {_CONTINUED}{new.number}.')
    try:
        client.call('PUT', f'{client.repo}/issues/{old.number}/lock', {'lock_reason': 'resolved'})
        lines.append(f'locked   #{old.number}')
    except Exception as failed:  # noqa: BLE001 -- a forge without the lock API is said, never fatal
        lines.append(f'not locked #{old.number}: {failed}')
    return tuple(lines)


def tick(root: Path, client_of: Callable[[Path], Client] | None = None, *, at: int = AT) -> tuple[str, ...]:
    """The scheduled run inside the reclaim's origin phase: :func:`roll` with apply; a failure is one line."""
    if client_of is None:
        from dev_lab.dev.forgeclient import client_for as client_of  # noqa: PLC0415 -- forge only when ticking
    try:
        return roll(client_of(root), at=at, apply=True)
    except Exception as failed:  # noqa: BLE001 -- the reclaim run never crashes on the board
        return (f'board not rolled: {failed}',)


def main(argv: list[str] | None = None) -> int:
    """Say whether the board is past its limit; ``--apply`` rolls it over."""
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.boardroll', description=main.__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='a checkout of the repository (default: cwd)')
    parser.add_argument('--at', type=int, default=AT, help=f'comments past which it rolls (default {AT})')
    parser.add_argument('--apply', action='store_true', help='open the successor, move the label, lock the old one')
    args = parser.parse_args(argv)
    lines = roll(client_for(args.repo), at=args.at, apply=args.apply)
    for line in lines or (f'board within {args.at} comments',):
        emit(line)
    return 1 if any(re.match(r'(FAILED|board: )', line) for line in lines) else 0


if __name__ == '__main__':
    raise SystemExit(main())

# ORIGINAL: 2026-12-07, the D410 board rolls over past its comment limit (v1 #705)
__provenance__ = ('original',)

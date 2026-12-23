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
5. the predecessor gets a final ``continued at #N`` comment and is RETIRED (:func:`retire`): closed and locked.

ONE OPEN BOARD, CHECKED ON THE FORGE EACH TICK (:func:`strays`; the user's finding, 2026-12-23). The steps above ran
and nothing looked at what they left: #705 stood open at 11662 comments, because its successor had been opened by hand
and named no predecessor, so no chain led to it. Now every open issue is read, and each that was ever a board and is not
the live one is retired in that tick: it carries the board's title (:func:`stem`), the label moved off it (its timeline
says so, asked only of an issue past the limit), or the label still (a successor opened by hand keeps the highest
number). Any OTHER open issue past the limit is said. What a tick could not mend is a :data:`PROBLEM` line: said at the
next session start and, the first time a host meets it, on the live board, which every seat hears (:func:`_tell`).

A RETIRED BOARD STAYS RETIRED (measured 2026-12-17 on a consumer: its predecessor stood closed but NOT locked -- the
lock's failure only reached a reclaim log -- and held 11002 comments, 494 that day from every seat):

* the predecessors are a CHAIN, each successor's body naming its own (:func:`marker`), walked from the live board
  (:func:`predecessors`); every :func:`roll` re-checks each and retires the one still open or unlocked, idempotently;
* :func:`lock` is the ONE lock call, made only where the forge lets this login lock (:func:`_may_lock`: a repository
  admin); elsewhere the refusal of a post carries it alone. A lock refused all the same is a ``NOT LOCKED`` line,
  which the next session start says (:func:`dev_lab.dev.reclaimrun.unreported`) and every tick retries;
* ``forge issue comment`` (and ``reopen``) on a retired board is refused before any write, naming the live board
  (``BOARD-IS-RETIRED``, forum PASS 2026-12-17, D656; :func:`post_refusal`);
* ``board`` is accepted wherever ``forge issue comment|view|lock`` takes a number (:func:`issue_ref`), resolved to
  the ONE open issue labeled :data:`BOARD` (:func:`door`); ``forge issue lock <n|board>`` is :func:`locked`;
* the live board's number is remembered beside the reclaim logs (:func:`remember`) so the session start names it
  and the door to post there, ``forge issue comment board`` (:func:`banner`).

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

__all__ = [
    'AT',
    'BOARD',
    'NOT_LOCKED',
    'PROBLEM',
    'RETIRED',
    'SUFFIX',
    'BoardRefused',
    'banner',
    'comment_count',
    'door',
    'issue_ref',
    'live',
    'lock',
    'locked',
    'main',
    'marker',
    'post_refusal',
    'predecessors',
    'remember',
    'retire',
    'roll',
    'stem',
    'strays',
    'tick',
]

#: The label whose ONE open issue is the board (D410).
BOARD: Final = 'board'
#: Comments past which the board rolls over.
AT: Final = 1000
#: What a successor's title adds to its predecessor's.
SUFFIX: Final = ' (continued)'
_CONTINUED: Final = 'continued at #'
#: The refusal of a post on a retired board (PROPOSED).
RETIRED: Final = 'BOARD-IS-RETIRED'
#: How a line says a retired board's lock was refused: the head the session start reports.
NOT_LOCKED: Final = 'NOT LOCKED'
#: How a line says a tick left the board wrong and could not mend it.
PROBLEM: Final = 'BOARD PROBLEM:'
#: The file beside the reclaim logs holding the problems this host already told the board.
_TOLD: Final = 'board.told'
#: How many open issues one listing request asks.
_PAGE: Final = 50
#: The file beside the reclaim logs that remembers the live board's number for the session start.
_REMEMBERED: Final = 'board.live'
#: How many predecessors the chain walk reads at most: a bound, never reached by a real board.
_CHAIN: Final = 64
_SUCCESSOR_OF: Final = re.compile(r'<!-- dev_lab\.dev\.boardroll successor-of #(\d+) -->')
#: A successor rolled by hand before :func:`marker` existed opens ``Continues #N`` (v1 #3408 of #705, 2026-12-07).
_CONTINUES: Final = re.compile(r'\A\s*Continues #(\d+)\b')


class BoardRefused(ValueError):
    """A verb naming the board is refused: no ONE board, a retired one posted on, or a lock refused; said whole."""


def marker(predecessor: int) -> str:
    """The last line of a successor's body, naming its predecessor: what makes a rollover findable and race-safe."""
    return f'<!-- dev_lab.dev.boardroll successor-of #{predecessor} -->'


def _raw(client: Client, number: int) -> dict[str, object]:
    found = client.call('GET', f'{client.repo}/issues/{number}')
    return cast('dict[str, object]', found) if isinstance(found, dict) else {}


def comment_count(client: Client, number: int) -> int:
    """How many comments issue *number* holds, as the forge counts them (both forges answer ``comments``)."""
    return int(cast('int', _raw(client, number).get('comments', 0)))


def _boards(client: Client) -> tuple[Issue, ...]:
    return client.issue_list(state='open', limit=50, labels=(BOARD,))


def _not_one(boards: tuple[Issue, ...]) -> str:
    held = ', '.join(f'#{one.number}' for one in boards) or 'none'
    return (
        f'board: {len(boards)} open issues carry `{BOARD}` ({held}); it names ONE. '
        f'Door: forge issue label <N> --add {BOARD} / --remove {BOARD}'
    )


def live(client: Client) -> Issue | None:
    """The board: the ONE open issue labeled :data:`BOARD`; ``None`` when none carries it, or several of two lines.

    Several of ONE line (:func:`stem`) are a successor opened by hand beside its predecessor: the newest is the board.
    """
    boards = _boards(client)
    return max(boards, key=lambda one: one.number) if len({stem(one.title) for one in boards}) == 1 else None


def stem(title: str) -> str:
    """*title* without what each successor added: every board of one line shares it."""
    while title.endswith(SUFFIX):
        title = title.removesuffix(SUFFIX)
    return title


def _open(client: Client) -> list[dict[str, object]]:
    """Every open issue as the forge says it, pull requests left out."""
    found: list[dict[str, object]] = []
    for page in range(1, 1000):
        query = f'state=open&type=issues&limit={_PAGE}&per_page={_PAGE}&page={page}'
        rows = cast('list[dict[str, object]]', client.call('GET', f'{client.repo}/issues?{query}') or [])
        found += [row for row in rows if not row.get('pull_request')]
        if len(rows) < _PAGE:
            break
    return found


def _was_labeled(client: Client, number: int) -> bool:
    """Whether issue *number*'s timeline opens with the board's label put on it."""
    path = f'{client.repo}/issues/{number}/timeline?limit={_PAGE}&per_page={_PAGE}'
    rows = cast('list[dict[str, object]]', client.call('GET', path) or [])
    labels = [cast('dict[str, object]', row.get('label') or {}) for row in rows]
    return any(one.get('name') == BOARD for one in labels)


def strays(client: Client, board: Issue, *, at: int = AT) -> tuple[tuple[int, ...], tuple[str, ...]]:
    """``(open issues that were a board and are not *board*, a PROBLEM line per other open issue past *at*)``."""
    old: list[int] = []
    long: list[str] = []
    for row in _open(client):
        number, count = int(cast('int', row['number'])), int(cast('int', row.get('comments', 0)))
        if number == board.number:
            continue
        labels = {str(one.get('name')) for one in cast('list[dict[str, object]]', row.get('labels') or [])}
        named = stem(str(row.get('title', ''))) == stem(board.title) or BOARD in labels
        if named or (count > at and _was_labeled(client, number)):
            old.append(number)
        elif count > at:
            long.append(f'{PROBLEM} #{number} holds {count} comments, past {at}, and is no board: its owner opens a '
                        'successor and closes it')  # fmt: skip
    return tuple(sorted(old, reverse=True)), tuple(long)


def issue_ref(text: str) -> int | str:
    """An issue argument: its number, or :data:`BOARD` -- the live board, resolved by :func:`door`."""
    if text == BOARD:
        return BOARD
    try:
        return int(text)
    except ValueError:
        msg = f'{text!r} is neither an issue number nor `{BOARD}` (the ONE open issue labeled `{BOARD}`)'
        raise argparse.ArgumentTypeError(msg) from None


def _resolved(client_of: Callable[[], Client], ref: int | str, *, posts: bool) -> tuple[int | None, str | None]:
    """``(number, refusal)``; the number is ``None`` when the forge cannot say (a number then admits)."""
    try:
        client = client_of()
        board = live(client) if ref == BOARD else None
        if ref == BOARD and board is None:
            return None, _not_one(_boards(client))
        number = board.number if board else int(ref)
        return number, post_refusal(client, number) if posts else None
    except (OSError, LookupError, TypeError, ValueError) as failed:
        return None, f'`{BOARD}` names no issue: the forge could not say ({failed})' if ref == BOARD else None


def door(client_of: Callable[[], Client], ref: int | str, *, posts: bool) -> int:
    """The issue *ref* names (:data:`BOARD`: the live board), a post on it admitted.

    A read naming a number builds no client. A forge that cannot say admits a number: the verb meets the same forge.

    Raises:
        BoardRefused: *ref* is :data:`BOARD` and no ONE board resolves, or *posts* and it is a retired board
            (:func:`post_refusal`).

    """
    if ref != BOARD and not posts:
        return int(ref)
    number, said = _resolved(client_of, ref, posts=posts)
    if said:
        raise BoardRefused(said)
    return int(ref) if number is None else number


def predecessors(client: Client, board: Issue) -> tuple[int, ...]:
    """Every board *board* continues, newest first, each named by its successor.

    A successor names its predecessor by :func:`marker`, or -- rolled by hand -- by the ``Continues #N`` it opens with.
    """
    chain: list[int] = []
    body = board.body
    while (
        (found := _SUCCESSOR_OF.search(body) or _CONTINUES.match(body))
        and int(found[1]) not in chain
        and len(chain) < _CHAIN
    ):
        chain.append(int(found[1]))
        body = str(_raw(client, chain[-1]).get('body') or '')
    return tuple(chain)


def post_refusal(client: Client, number: int) -> str | None:
    """Why a post on issue *number* is refused: it was a board and is not the live one, OPEN or closed; ``None`` admits.

    It was one when it carries the board's title, or the live board's chain names it (v1 #705: never closed, 6964
    unread posts in 16 days). The board unresolved admits.
    """
    if (board := live(client)) is None or number == board.number:
        return None
    issue = client.issue_view(number)
    if stem(issue.title) != stem(board.title) and number not in predecessors(client, board):
        return None
    return (
        f'{RETIRED}: #{number} is a retired board; the board continues at #{board.number}, the ONE open issue '
        f'labeled `{BOARD}` (found by its label, never by a number), so a post here reaches no seat. '
        f'Door: forge issue comment {BOARD} --body "<text>"\n'
        f'details: docs-src/dev/refusals.md#{RETIRED.lower()} (dev-lab)'
    )


def lock(client: Client, number: int) -> None:
    """The ONE lock of a retired board: ``PUT <repo>/issues/<n>/lock`` (the path GitHub and Gitea share)."""
    client.call('PUT', f'{client.repo}/issues/{number}/lock', {'lock_reason': 'resolved'})


def locked(client: Client, number: int) -> str:
    """:func:`lock` issue *number*: ``locked   #N``, or the ``NOT LOCKED #N: <cause>`` line when the forge refuses."""
    try:
        lock(client, number)
    except (OSError, ValueError) as failed:  # a forge failure is an OSError; the line is the alarm, retried
        return f'{NOT_LOCKED} #{number}: {failed}'
    return f'locked   #{number}'


def _may_lock(client: Client) -> bool:
    """Whether this login may lock an issue: a repository admin; a forge that does not say is asked by the lock."""
    found = client.call('GET', client.repo)
    allowed = cast('dict[str, object]', found).get('permissions') if isinstance(found, dict) else None
    return bool(cast('dict[str, object]', allowed).get('admin')) if isinstance(allowed, dict) else True


def retire(client: Client, number: int, *, apply: bool = True) -> tuple[str, ...]:
    """Close and lock board *number*, each step only when not yet done; a refused lock is a NOT LOCKED line.

    A login that may not lock does not try (:func:`_may_lock`): it was refused on every tick, said where no one read.
    """
    raw = _raw(client, number)
    lines: list[str] = []
    if raw.get('state') != 'closed':
        if apply:
            client.issue_close(number)
        lines.append(f'closed   #{number}' if apply else f'#{number} is a retired board still open')
    if raw.get('is_locked') or raw.get('locked'):  # Gitea says is_locked, GitHub locked
        return tuple(lines)
    if not _may_lock(client):
        return tuple(lines)
    if not apply:
        return (*lines, f'#{number} is a retired board not locked; locks with --apply')
    return (*lines, locked(client, number))


def _successors(client: Client, predecessor: int) -> list[Issue]:
    tag = marker(predecessor)
    return sorted(
        (one for one in client.issue_list(state='open', limit=50) if tag in one.body), key=lambda one: one.number
    )


def _body(old: Issue) -> str:
    return f'Continues #{old.number} ({old.url}), which passed its comment limit.\n\n{old.body.strip()}\n\n'


def roll(client: Client, *, at: int = AT, apply: bool = False) -> tuple[str, ...]:
    """Retire every board but the live one (:func:`strays`), then roll it over past *at* comments; each line says what.

    The forge is read AGAIN after the writes: another open board then is a :data:`PROBLEM`, whatever each step said.
    """
    if (board := live(client)) is None:
        return (f'{PROBLEM} {_not_one(_boards(client))}',)
    open_, long = strays(client, board, at=at)
    lines: list[str] = []
    for one in dict.fromkeys((*open_, *predecessors(client, board))):
        if apply and one in open_ and BOARD in client.issue_view(one).labels:
            remove_label(client, one, BOARD)
            lines.append(f'unlabeled #{one}')
        lines += retire(client, one, apply=apply)
    lines += _rolled(client, board, at=at, apply=apply)
    if apply and lines and (after := live(client)) is not None:
        lines += [f'{PROBLEM} #{one} was a board and is still open' for one in strays(client, after, at=at)[0]]
    return (*lines, *long)


def _rolled(client: Client, old: Issue, *, at: int, apply: bool) -> tuple[str, ...]:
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
        return (*lines, f'{PROBLEM} no successor of #{old.number} reads back')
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
    return (*lines, *retire(client, old.number))


def remember(root: Path, board: Issue | None) -> None:
    """Keep the live *board*'s number beside *root*'s reclaim logs for :func:`banner`; none forgets it."""
    path = root / 'output' / 'logs' / _REMEMBERED
    if board is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{board.number}\n', encoding='utf-8')


def banner(root: Path) -> str | None:
    """The session start's line naming the live board, as the last tick found it; ``None`` when none is known."""
    path = root / 'output' / 'logs' / _REMEMBERED
    number = path.read_text(encoding='utf-8').strip() if path.is_file() else ''
    if not number.isdigit():
        return None
    return f'[board] the board is #{number} -- post with: forge issue comment {BOARD} --body "<text>"'


def _tell(root: Path, client: Client, board: Issue | None, lines: tuple[str, ...]) -> None:
    """Post each PROBLEM or NOT LOCKED line on the live *board* the first time this host meets it."""
    path = root / 'output' / 'logs' / _TOLD
    told = path.read_text(encoding='utf-8').splitlines() if path.is_file() else []
    now = [line for line in lines if line.startswith((PROBLEM, NOT_LOCKED))]
    fresh = [line for line in now if re.sub(r'\d+ comments', '', line) not in told]
    if fresh and board is not None:
        client.issue_comment(board.number, '**[boardroll]** the board tick could not mend this:\n' +
                             '\n'.join(f'- {line}' for line in fresh))  # fmt: skip
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '\n'.join([*told, *(re.sub(r'\d+ comments', '', line) for line in fresh)]) + '\n', encoding='utf-8'
        )


def tick(root: Path, client_of: Callable[[Path], Client] | None = None, *, at: int = AT) -> tuple[str, ...]:
    """The scheduled run inside the reclaim's origin phase: :func:`roll` with apply, the live board remembered."""
    if client_of is None:
        from dev_lab.dev.forgeclient import client_for as client_of  # noqa: PLC0415 -- forge only when ticking
    try:
        client = client_of(root)
        lines = roll(client, at=at, apply=True)
        board = live(client)
        remember(root, board)
        _tell(root, client, board, lines)
    except Exception as failed:  # noqa: BLE001 -- the reclaim run never crashes on the board
        return (f'{PROBLEM} not rolled: {failed}',)
    return lines


def main(argv: list[str] | None = None) -> int:
    """Say whether the board is past its limit; ``--apply`` rolls it over."""
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.boardroll', description=main.__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='a checkout of the repository (default: cwd)')
    parser.add_argument('--at', type=int, default=AT, help=f'comments past which it rolls (default {AT})')
    parser.add_argument('--apply', action='store_true', help='open the successor, move the label, retire the old one')
    args = parser.parse_args(argv)
    lines = roll(client_for(args.repo), at=args.at, apply=args.apply)
    for line in lines or (f'board within {args.at} comments',):
        emit(line)
    return 1 if any(line.startswith((PROBLEM, NOT_LOCKED)) for line in lines) else 0


if __name__ == '__main__':
    raise SystemExit(main())

# ORIGINAL: 2026-12-07, the D410 board rolls over past its comment limit (v1 #705)
__provenance__ = ('original',)

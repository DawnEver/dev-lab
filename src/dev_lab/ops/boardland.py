"""THE BOARD LAND (D586 M1): inside an open wave, the tick lands the head the review seat marked LAND on the board.

User ruling D586: landing stalled whenever the integrator was away, though every fact it waited on was on the board.
So while a break-glass wave is open (:mod:`dev_lab.ops.wave`), the break-glass host's tick
(:meth:`dev_lab.ops.breakglass.Server.tick`) lands a PR of the board's repo by itself when ALL hold:

* the LATEST verdict line the review seat (``[ops.breakglass.board] review_seat``) posted about it on the board issue
  is ``**LAND**`` -- not ``**LAND, pending ... Rule 6 ack**``, not ``**FIX**`` (a newer FIX is a later line, so the
  latest line wins);
* that LAND names the PR's CURRENT head by sha (the match ``forge land`` makes since dev-lab#1696,
  :mod:`dev_lab.dev.forgelandverdict`).

A line is ABOUT a PR when it names its head sha, cites its number (``#N``) or names its task (``pr/<task>/...``); a
post is the seat's when it carries the seat's tag (``[Rev·2·...`` or ``[Rev-2 ...`` for ``Rev-2``). What the
board says is read here; the merge is the server's ONE admission and merge (``_locked_land``): the integrator role's
bounds -- the served repos, the integration branch, consent and hold labels, the wave's cap -- stay.

A PR the seat judged but this tick does not land is REFUSED, and the refusal is posted to the board ONCE per
``(PR, head, cause)``, naming its cause and its door (every wall teaches). A PR the seat never named is not judged.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, MutableSet, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.ops import request as requests
from dev_lab.ops.breakglassforge import Posted
from dev_lab.ops.config import Board
from dev_lab.ops.wavesweep import Listing, Pull, policy_at_base

__all__ = ['FIX', 'LAND', 'LANDS', 'PENDING', 'BoardForge', 'Said', 'judge', 'seat_lines', 'seat_tag', 'sweep']

LAND: Final = 'LAND'
#: ``**LAND, pending ... Rule 6 ack**``: a LAND that waits on an owner's ack (D586 M3 reads it too).
PENDING: Final = 'LAND-PENDING-ACK'
FIX: Final = 'FIX'
#: :func:`judge`'s answer for a PR that lands: no cause, no door.
LANDS: Final = ('', '')

_WORD: Final = re.compile(r'\*\*(LAND|FIX)\b([^*]*)\*\*')
#: A head sha: 7-40 hex holding a digit (so no English word), never a ``c<digits>`` comment reference.
_SHA: Final = re.compile(r'\b(?!c\d+\b)(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b')
_CITED: Final = re.compile(r'#(\d+)')


def seat_tag(seat: str) -> re.Pattern[str]:
    """The tag opening a post by *seat*: ``Rev-2`` matches ``[Rev·2·claude ...`` and ``[Rev-2 ...``."""
    name, _, number = seat.rpartition('-')
    if not name:
        return re.compile(rf'\[\s*{re.escape(seat)}\b')
    return re.compile(rf'\[\s*{re.escape(name)}\s*[-·]\s*{re.escape(number)}(?!\d)')


@dataclass(frozen=True)
class Said:
    """One verdict line of the review seat: its word, the shas and PR numbers it names, its text, its place."""

    word: str
    shas: tuple[str, ...]
    cited: tuple[int, ...]
    text: str
    order: tuple[int, int]

    def about(self, pull: Pull) -> bool:
        """Whether this line speaks of *pull*: its head sha, its number, or its task."""
        if self.names(pull.head) or pull.number in self.cited:
            return True
        prefix, _, rest = pull.branch.partition('/')
        task, under, _ = rest.partition('/')
        return (
            prefix == 'pr'
            and bool(under)
            and bool(task)
            and re.search(rf'(?<![\w-]){re.escape(task)}(?![\w-])', self.text) is not None
        )

    def names(self, head: str) -> bool:
        """Whether a sha of this line is *head* (a prefix of it)."""
        return any(head.startswith(sha) for sha in self.shas)


def seat_lines(bodies: Sequence[str], seat: str) -> list[Said]:
    """Every verdict line of *seat*'s posts among the board's comment *bodies* (oldest first), in reading order."""
    tag = seat_tag(seat)
    found: list[Said] = []
    for at, body in enumerate(bodies):
        if tag.search(body) is None:
            continue
        for row, line in enumerate(body.splitlines()):
            if (word := _WORD.search(line)) is None:
                continue
            kind = FIX if word.group(1) == 'FIX' else PENDING if 'pending' in word.group(2).lower() else LAND
            shas = tuple(dict.fromkeys(_SHA.findall(line)))
            cited = tuple(int(one) for one in _CITED.findall(line))
            found.append(Said(kind, shas, cited, line.strip(), (at, row)))
    return found


def judge(pull: Pull, said: Iterable[Said]) -> tuple[str, str] | tuple[()] | None:
    """*pull* against the seat's lines: ``None`` it lands, ``(cause, door)`` refused, ``()`` never named."""
    about = [one for one in said if one.about(pull)]
    if not about:
        return None
    latest = max(about, key=lambda one: one.order)
    quoted = f'`{latest.text[:160]}`'
    head = pull.head[:12]
    if latest.word == FIX:
        return (f'the review seat\'s latest verdict is a FIX: {quoted}',
                'fix what it names; the review seat posts **LAND** at the new head')  # fmt: skip
    if latest.word == PENDING:
        return (f'the LAND waits on a Rule 6 ack: {quoted}',
                'the named owner posts its one-line ack; the review seat then posts **LAND** at the head')  # fmt: skip
    if not latest.names(pull.head):
        return (f'the latest LAND names {", ".join(latest.shas) or "no sha"}, not the head {head}: {quoted}',
                f'the review seat judges the head {head} and posts **LAND** naming it')  # fmt: skip
    return LANDS


class BoardForge(Listing, Protocol):
    """What the board land reads and posts on the board repo's forge."""

    def posts(self, number: int) -> Sequence[Posted]:
        """Every comment on issue *number* with when it was posted, oldest first."""
        ...

    def comment(self, number: int, body: str) -> None:
        """Comment on issue *number*."""
        ...


def sweep(
    board: Board, forge_for: Callable[[str], BoardForge], *, wave: Callable[[], str | None],
    land: Callable[[requests.Merge], str | None], refused: type[Exception], posted: MutableSet[str],
    board_posts: Sequence[Posted],
) -> list[str]:  # fmt: skip
    """Land, through *land*, each PR of the board's repo its review seat marked LAND at its head; what was said.

    No open wave (*wave* ``None``): nothing is read. A refusal -- the board's or the admission's (*refused*, a forge
    failure) -- is posted on the board once per ``(PR, head, cause)``; *posted* holds the keys already posted.
    *board_posts* is the board issue as this tick read it (``forge.posts(board.issue)``, read once per tick).
    """
    if (held := wave()) is None:
        return []
    forge = forge_for(board.repo)
    repo = forge_of_url(board.repo).identity
    said = seat_lines([one.body for one in board_posts], board.review_seat)
    lines: list[str] = []
    for pull in _integrating(forge, repo):
        found = judge(pull, said)
        if found is None:
            continue
        if found == LANDS:
            reason = f'wave {held}: review seat {board.review_seat} marked LAND at {pull.head[:12]} on #{board.issue}'
            try:
                landed = land(requests.Merge(repo, pull.number, pull.head, reason))
            except (refused, ForgeCallFailed) as why:
                found = (f'the merge was refused: {str(why).splitlines()[0]}',
                         'fix what the refusal names; the next tick retries')  # fmt: skip
            else:
                lines += [] if landed is None else [f'[board] {repo}#{pull.number} landed: {landed}']
                if wave() is None:  # the cap closed the wave
                    return lines
                continue
        lines += _refuse(forge, board=board, repo=repo, pull=pull, found=found, posted=posted)
    return lines


def _integrating(forge: BoardForge, repo: str) -> list[Pull]:
    """Every open, non-draft PR of *forge* into the integration branch its base declares."""
    found: list[Pull] = []
    for pull in forge.open_pulls():
        try:
            if not pull.draft and policy_at_base(forge, pull.base, repo).integration == pull.base:
                found.append(pull)
        except ValueError:
            continue
    return found


def _refuse(
    forge: BoardForge, *, board: Board, repo: str, pull: Pull, found: tuple[str, str], posted: MutableSet[str]
) -> list[str]:
    """Say *pull*'s refusal, and post it on the board unless its ``(PR, head, cause)`` was posted; what was said."""
    cause, door = found
    lines = [f'[board] {repo}#{pull.number} REFUSED: {cause} -- door: {door}']
    key = f'{pull.number}@{pull.head}:{cause}'
    if key in posted:
        return lines
    try:
        forge.comment(
            board.issue, f'[land tick] #{pull.number} at {pull.head[:12]} NOT landed: {cause} -- door: {door}'
        )
    except (OSError, ForgeCallFailed) as failed:
        return [*lines, f'[board] refusal post failed: {failed} -- door: the next tick retries']
    posted.add(key)
    return lines

"""``forge asks [--older-than N]``: the open-asks queue -- every unanswered ``Ask:`` on an open thread.

An ask is a line ``Ask: <addressee> -- <question>`` in a forge comment. It stays OPEN until a
LATER comment on the same thread comes from the addressee: a comment whose provenance stamp
(:mod:`dev_lab.dev.forgestamp`, ``[<seat> · <agent> · <branch>]``) names the addressee as its seat or agent, or whose
forge author is the addressee (a human answers unstamped). Only a thread's LATEST ask counts. Every open issue --
boards included -- and every open pull request of the checkout's forge repo is read, comments through
:mod:`dev_lab.dev.issuecomments` (whose pager stops on a repeated page).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgework import Client
from dev_lab.dev.issuecomments import IssueComment, issue_comments

__all__ = ['OpenAsk', 'ask_of', 'main', 'open_ask', 'open_asks', 'seats_of']

#: The marker line: ``Ask: <addressee> -- <question>``.
_ASK: Final = re.compile(r'^\s*Ask:\s*(?P<to>[^\s].*?)\s+--\s+(?P<question>.+?)\s*$', re.MULTILINE)

#: The provenance stamp a comment opens with: ``[<seat> · <agent> · <branch>]``.
_STAMP: Final = re.compile(r'^\s*\[(?P<inner>[^\]\n]+)\]')

#: How many open threads of each kind one run reads at most.
_THREADS: Final = 1000

_DAY_S: Final = 86400


@dataclass(frozen=True)
class OpenAsk:
    """One unanswered ask: the thread, who is asked, what, by whom, when, and its age in whole days."""

    issue: int
    addressee: str
    question: str
    asker: str
    asked: str
    age_days: int


def ask_of(body: str) -> tuple[str, str] | None:
    """The LAST ``Ask:`` marker line of *body* as ``(addressee, question)``, else ``None``."""
    found = list(_ASK.finditer(body))
    return (found[-1]['to'], found[-1]['question']) if found else None


def seats_of(comment: IssueComment) -> frozenset[str]:
    """Who *comment* speaks as: its stamp's seat and agent, and its forge author."""
    stamped = _STAMP.match(comment.body)
    parts = [one.strip() for one in stamped['inner'].split(' · ')[:2]] if stamped else []
    return frozenset(one for one in (*parts, comment.author) if one)


def _when(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def open_ask(thread: Sequence[IssueComment], now: datetime) -> OpenAsk | None:
    """The thread's latest ask when no LATER comment comes from its addressee, else ``None``."""
    asked = [(i, one, found) for i, one in enumerate(thread) if (found := ask_of(one.body))]
    if not asked:
        return None
    index, comment, (to, question) = asked[-1]
    if any(to in seats_of(later) for later in thread[index + 1 :]):
        return None
    asker = ' · '.join(sorted(seats_of(comment) - {comment.author})) or comment.author
    age = int((now - _when(comment.created)).total_seconds() // _DAY_S) if comment.created else 0
    return OpenAsk(comment.issue, to, question, asker, comment.created, age)


def open_asks(threads: Iterable[Sequence[IssueComment]], now: datetime, *, older_than: int = 0) -> tuple[OpenAsk, ...]:
    """Every thread's open ask at least *older_than* days old, oldest first."""
    found = (one for thread in threads if (one := open_ask(thread, now)) and one.age_days >= older_than)
    return tuple(sorted(found, key=lambda one: (one.asked, one.issue)))


def _threads(client: Client) -> Iterable[tuple[IssueComment, ...]]:
    numbers = sorted(
        {one.number for one in client.issue_list(state='open', limit=_THREADS)}
        | {one.number for one in pr_list(client, state='open')}
    )
    return (issue_comments(client, number) for number in numbers)


def _render(ask: OpenAsk) -> str:
    return f'#{ask.issue}  {ask.age_days}d  {ask.addressee} <- {ask.asker}: {ask.question}'


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge asks', description='the open-asks queue')
    parser.add_argument('--older-than', type=int, default=0, metavar='N', help='only asks at least N days old')
    parser.add_argument('--json', action='store_true')
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """List the open asks of the checkout's forge repo; exit 1 on a forge failure."""
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    client = client_for(Path.cwd() if cwd is None else cwd, env=env, transport=transport)
    try:
        asks = open_asks(_threads(client), clock(), older_than=args.older_than)
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        emit(failed.report.attempts[-1].output, err=True)
        return 1
    if args.json:
        emit(json.dumps([dataclasses.asdict(one) for one in asks], indent=2))
    else:
        emit('\n'.join(map(_render, asks)) or '[forge] no open asks')
    return 0


__provenance__ = ('original',)

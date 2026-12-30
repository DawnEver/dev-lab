"""The Gitea mail transport: one labeled inbox issue per addressee, one comment per message (:class:`GiteaMailbox`).

The fallback of the server mailbox (:mod:`dev_lab.dev.mailserver`), and the only transport where none is declared.
Each addressee (a seat of the task ledger, or a session id) has ONE inbox issue, labeled :data:`MAILBOX` and titled
``inbox: <NAME>``, opened on the first send. A message's first line is its head ``[<from> -> <to> · <harness>]``
(:func:`head`), which :func:`dev_lab.dev.forum.seat_of` reads as its sender. Every write goes through the ONE forge
client (:func:`~dev_lab.dev.forgeclient.client_for`) and its journaled write door.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.issuecomments import IssueComment, issue_comments
from dev_lab.dev.mailtransport import Message

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['MAILBOX', 'TITLE', 'GiteaMailbox', 'head', 'parse_head']

#: The label every inbox issue carries: how the hearer and :meth:`GiteaMailbox.inbox` find them.
MAILBOX: Final = 'seat-inbox'
#: An inbox issue's title prefix; the addressee follows it.
TITLE: Final = 'inbox: '
#: A message's head: ``[<from> -> <to> · <harness>]`` and an optional `` re: c<id>``.
HEAD: Final = re.compile(r'^\[(?P<frm>[^\]\n]+?) -> (?P<to>[^\]\n]+?) · (?P<harness>[^\]\n]+)\](?: re: c(?P<re>\d+))?')
#: How far back ``who`` looks for each seat's last message.
WHO_HOURS: Final = 72.0
#: Message ids kept beside a cursor (the ``since`` boundary is inclusive).
SEEN_KEEP: Final = 500


def head(sender: str, to: str, harness: str, reply_to: str = '') -> str:
    """A message's first line (:data:`HEAD`)."""
    return f'[{sender} -> {to} · {harness}]' + (f' re: c{reply_to.lstrip("c")}' if reply_to else '')


def parse_head(body: str) -> tuple[str, str, str, str] | None:
    """``(from, to, harness, re)`` of *body*'s head; None when it opens with none."""
    found = HEAD.match(body.lstrip())
    return (found['frm'], found['to'], found['harness'], found['re'] or '') if found else None


def message_of(to: str, comment: IssueComment) -> Message:
    """*comment* on *to*'s inbox as a :class:`Message`; a comment with no head speaks as its author."""
    parsed = parse_head(comment.body)
    sender, harness, answers = (parsed[0], parsed[2], parsed[3]) if parsed else (comment.author, '?', '')
    return Message(str(comment.id), sender, to, harness, comment.created, comment.body, answers)


@dataclass(frozen=True)
class GiteaMailbox:
    """Slice 1's transport: one labeled inbox issue per addressee on the family forge, one comment per message."""

    client: Client

    def inbox(self, name: str, *, create: bool) -> int | None:
        """The number of *name*'s inbox issue; opened (and labeled) when *create* and none is; else None."""
        return self._boxes().get(name) or (self._open(name) if create else None)

    def _boxes(self) -> dict[str, int]:
        rows = self.client.issue_list(state='open', limit=100, labels=(MAILBOX,))
        return {one.title.removeprefix(TITLE): one.number for one in rows if one.title.startswith(TITLE)}

    def _open(self, name: str) -> int:
        made = self.client.issue_create(TITLE + name, f'The inbox of {name}: `python -m dev_lab.dev.mail send {name}`.')
        ensure_labels(self.client, [MAILBOX])
        add_label(self.client, made.number, MAILBOX)
        return made.number

    def send(self, to: str, body: str, *, sender: str, harness: str, reply_to: str = '') -> str:
        """Post *body* to *to*'s inbox issue under its head; the comment id."""
        number = self._boxes().get(to) or self._open(to)
        posted = self.client.issue_comment(number, f'{head(sender, to, harness, reply_to)}\n\n{body.rstrip()}\n')
        return str(posted.id)

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        """Comments on *to*'s inbox past *cursor* (``since`` and the ids seen at it); none without an inbox."""
        number = self.inbox(to, create=False)
        if number is None:
            return [], dict(cursor)
        held: list[Any] = list(cursor.get('seen') or [])
        stamp, seen = str(cursor.get('since') or ''), {str(s) for s in held}
        fresh = [c for c in issue_comments(self.client, number, since=stamp or None) if str(c.id) not in seen]
        if not fresh:
            return [], dict(cursor)
        kept = sorted(seen | {str(c.id) for c in fresh}, key=int)[-SEEN_KEEP:]
        return [message_of(to, c) for c in fresh], {'since': max([stamp, *(c.created for c in fresh)]), 'seen': kept}

    def addressees(self) -> dict[str, str]:
        """Each addressee holding an inbox issue -> ``#<n>``."""
        return {name: f'#{number}' for name, number in self._boxes().items()}

    def harnesses(self, now: datetime) -> dict[str, str]:
        """Each sender of the repository's comments in the last :data:`WHO_HOURS` -> its last declared harness."""
        client = self.client
        stamp = (now - timedelta(hours=WHO_HOURS)).strftime('%Y-%m-%dT%H:%M:%SZ')
        found: object = client.call('GET', f'{client.repo}/issues/comments?since={urllib.parse.quote(stamp)}&limit=50')
        rows: list[Any] = list(found) if isinstance(found, list) else []  # pyright: ignore[reportUnknownArgumentType]
        said: dict[str, str] = {}
        for row in sorted(rows, key=lambda r: int(r.get('id', 0))):
            if parsed := parse_head(str(row.get('body') or '')):
                said[parsed[0]] = parsed[2]
        return said


# original: split out of dev_lab.dev.mail (devlab-host slice 1 transport)
__provenance__ = ('original',)

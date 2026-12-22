"""MAIL (PROPOSED, toolchain 2026-12-10): any session, harness or machine sends addressed mail to a seat or session.

The devlab host's messaging surface (``docs-src/dev/devlab-host.md``). The CLI and the hearer speak only to a
:class:`MailTransport`; which one carries the mail is not theirs to know. Slice 1 ships :class:`GiteaMailbox`: each
addressee (a seat of the task ledger, or a session id) has ONE inbox issue, labeled :data:`MAILBOX` and titled
``inbox: <NAME>``, opened on the first send; each message is one comment on it whose first line is its head
``[<from> -> <to> · <harness>]`` (:func:`head`), which :func:`dev_lab.dev.forum.seat_of` reads as its sender. Every
write goes through the ONE forge client (:func:`~dev_lab.dev.forgeclient.client_for`) and its journaled write door.
With a host of the config source serving ``[ops.mail]``, the forge-a1 server mailbox (:mod:`dev_lab.dev.mailserver`)
is the primary transport and this one its fallback, used only while the server is unreachable
(:func:`~dev_lab.dev.mailserver.transport_for`); ``who`` then reads the server's presence and ``inbox --follow``
long-polls it.

* ``send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S] [--harness H] [--repo R]`` -- post it;
  the sender is ``--from``, else ``$LAB_SEAT`` (:data:`SEAT_ENV`); prints the message id.
* ``inbox [--seat S] [--follow] [--repo R]`` -- each new message to S printed WHOLE with its id, sender, addressee,
  harness and time, once (a machine-local cursor); ``--follow`` keeps polling (:data:`POLL_S`): the door of a harness
  with no hook (codex, agy).
* ``who [--repo R] [--json]`` -- who is addressable: over the server, each live session with its seat, harness and
  machine, and whether its machine's hearer delivers server mail to it (``hears``) or it must read ``inbox`` itself;
  over Gitea alone, each ledger seat with its tasks, its inbox, and the harness its last message declared.
* ``status <id> [--repo R]`` (PROPOSED) -- the server's delivery receipts of one message: each session a hearer
  delivered it to, on which machine, when.
* ``ping <seat|session> [--timeout S] [--from S] [--repo R]`` (PROPOSED) -- send a ``ping``; every hearer holding the
  addressee answers ``pong <id> session=<sid> machine=<host>`` without involving its agent; prints each pong heard
  within the timeout (none: exit 1 naming why).

A Claude session whose machine runs the hearer needs no polling: with a server declared the hearer reads the server
for every seat and session id it holds (:func:`dev_lab.dev._forgefeed_hear.hear_server`), and over Gitea it reads each
changed inbox issue (:func:`dev_lab.dev._forgefeed_hear.hear_mailbox`); either way the message reaches the inbox of
every session whose subscribed tasks hold the addressed seat (or whose id it is), whole, and the session's hooks show
it on its next turn. A session no hearer covers (``who`` says so) reads ``inbox`` itself.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.compute.durable import durable_text
from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.forgethreads import feed_dir, read_json
from dev_lab.dev.harness import SEAT_ENV, context
from dev_lab.dev.issuecomments import IssueComment, issue_comments
from dev_lab.dev.mailserver import FallbackTransport, MailRefused, MailUnreachable, ServerTransport, transport_for
from dev_lab.dev.mailtransport import MailTransport, Message

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['MAILBOX', 'PING', 'GiteaMailbox', 'head', 'inbox_once', 'is_ping', 'is_pong', 'main', 'parse_head', 'pong',
           'who']  # fmt: skip

#: The label every inbox issue carries: how the hearer and :meth:`GiteaMailbox.inbox` find them.
MAILBOX: Final = 'seat-inbox'
#: An inbox issue's title prefix; the addressee follows it.
TITLE: Final = 'inbox: '
#: A message's head: ``[<from> -> <to> · <harness>]`` and an optional `` re: c<id>``.
HEAD: Final = re.compile(r'^\[(?P<frm>[^\]\n]+?) -> (?P<to>[^\]\n]+?) · (?P<harness>[^\]\n]+)\](?: re: c(?P<re>\d+))?')
#: The poll period of ``inbox --follow`` over Gitea alone; over the server it is the long-poll's wait instead.
POLL_S: Final = 30.0
#: How far back ``who`` looks for each seat's last message.
WHO_HOURS: Final = 72.0
#: Message ids kept beside a cursor (the ``since`` boundary is inclusive).
SEEN_KEEP: Final = 500
#: A ping's whole body: the hearer answers it with :func:`pong` instead of delivering it.
PING: Final = 'ping'
#: A pong's whole body: ``pong <ping id> session=<sid> machine=<host>``.
PONG: Final = re.compile(r'^pong (?P<id>\d+) session=(?P<session>\S+) machine=(?P<machine>\S*)$')
#: How long ``ping`` waits for pongs by default (s): a hearer ticks about once a minute.
PING_WAIT_S: Final = 90.0
USAGE: Final = (
    'usage: python -m dev_lab.dev.mail send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S]'
    ' [--harness H] [--repo R] | inbox [--seat S] [--follow] [--repo R] | who [--repo R] [--json]'
    ' | status <id> [--repo R] | ping <seat|session> [--timeout S] [--from S] [--repo R]'
)
VERBS: Final = frozenset({'send', 'inbox', 'who', 'status', 'ping'})


def is_ping(body: str) -> bool:
    """Whether *body* is a ping (:data:`PING`)."""
    return body.strip() == PING


def pong(ping_id: str, *, session: str, machine: str) -> str:
    """The hearer's answer to ping *ping_id* from *session* on *machine* (:data:`PONG`)."""
    return f'pong {ping_id} session={session} machine={machine}'


def is_pong(body: str) -> bool:
    """Whether *body* is a pong (:data:`PONG`)."""
    return PONG.match(body.strip()) is not None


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


def _cursor(where: str, name: str) -> Path:
    return feed_dir() / 'mail' / where / f'{name}.json'


def inbox_once(transport: MailTransport, name: str, *, where: str) -> list[str]:
    """Each message to *name* not printed before on this machine (cursor keyed by *where*), whole, oldest first."""
    path = _cursor(where, name)
    messages, moved = transport.since(name, read_json(path))
    if messages:
        path.parent.mkdir(parents=True, exist_ok=True)
        durable_text(path, json.dumps(moved))
    return [m.rendered() for m in messages]


def who(transport: MailTransport, by_task: Mapping[str, str], *, now: datetime) -> list[dict[str, Any]]:
    """Each ledger seat and each addressee with an inbox: its tasks, its inbox, and its last declared harness."""
    boxes, harness = transport.addressees(), transport.harnesses(now)
    return [
        {
            'seat': name,
            'tasks': sorted(t for t, s in by_task.items() if s == name),
            'inbox': boxes.get(name, ''),
            'harness': harness.get(name, ''),
        }
        for name in sorted({*by_task.values(), *boxes})
    ]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.mail', usage=USAGE)
    verbs = parser.add_subparsers(dest='verb')
    s = verbs.add_parser('send')
    s.add_argument('to')
    s.add_argument('--body-file', required=True)
    s.add_argument('--reply-to', default='')
    s.add_argument('--from', dest='sender', default='')
    s.add_argument('--harness', default='')
    i = verbs.add_parser('inbox')
    i.add_argument('--seat', default='')
    i.add_argument('--follow', action='store_true')
    w = verbs.add_parser('who')
    w.add_argument('--json', action='store_true')
    st = verbs.add_parser('status')
    st.add_argument('id')
    p = verbs.add_parser('ping')
    p.add_argument('to')
    p.add_argument('--timeout', type=float, default=PING_WAIT_S)
    p.add_argument('--from', dest='sender', default='')
    for sub in (s, i, w, st, p):
        sub.add_argument('--repo', default='')
    return parser


def _refuse(what: str) -> int:
    emit(f'MAIL REFUSED: no {what} -- door: pass --{what} <SEAT> or set {SEAT_ENV}=<SEAT> in this shell', err=True)
    return 2


def _body(path: str, stdin: str | None) -> str:
    if path == '-':
        return sys.stdin.read() if stdin is None else stdin
    return Path(path).read_text(encoding='utf-8')


def _inbox(transport: MailTransport, name: str, *, where: str, follow: bool, sleep: Callable[[float], None]) -> int:
    pause = POLL_S
    if follow and isinstance(transport, FallbackTransport):  # the server long-polls: no sleep between reads
        transport, pause = replace(transport, primary=replace(transport.primary, wait=POLL_S)), 0.0
    while True:
        try:
            for message in inbox_once(transport, name, where=where):
                emit(message, flush=True)
        except (ForgeCallFailed, OSError) as failed:
            if not follow:
                raise
            emit(f'MAIL-POLL-ERROR {type(failed).__name__}: {failed}', flush=True)
        if not follow:
            return 0
        sleep(pause)


def _present(transport: MailTransport, *, as_json: bool) -> bool:
    """Print the server's presence (``GET /presence``) when it carries mail and answers; whether it did."""
    if not isinstance(transport, FallbackTransport):
        return False
    try:
        said = transport.primary.presence()
    except MailUnreachable:
        return False
    if as_json:
        emit(json.dumps(said, indent=2))
        return True
    for r in said['presence']:
        hears = 'hears' if r.get('hears') == 'server' else 'NOT HEARD: reads `mail inbox` itself'
        line = f'{r["seat"] or "-":14s} {r["session"]:38s} {r["harness"] or "-":8s} {r["machine"]} ({r["age_s"]:.0f} s)'
        emit(f'{line} {hears}')
    return True


def _server(transport: MailTransport, verb: str) -> ServerTransport:
    if isinstance(transport, FallbackTransport):
        return transport.primary
    msg = f'`mail {verb}` reads the server mailbox -- door: declare [ops.mail] on one host of the config source'
    raise MailRefused(msg)


def _status(transport: MailTransport, message_id: str) -> int:
    found = _server(transport, 'status').receipts(message_id.lstrip('c'))
    if not found:
        emit(f'c{message_id.lstrip("c")}: no receipt yet -- no hearer has delivered it (`mail who` names who hears)')
        return 1
    for r in found:
        emit(f'c{message_id.lstrip("c")} delivered to {r["session"]} on {r["machine"] or "?"} at {r["at"]}')
    return 0


def _ping(
    transport: MailTransport, to: str, *, sender: str, harness: str, timeout: float, clock: Callable[[], float]
) -> int:
    server = _server(transport, 'ping')
    sent = server.send(to, PING, sender=sender, harness=harness)
    emit(f'ping c{sent} to {to}; waiting {timeout:.0f} s for pongs to {sender}', flush=True)
    cursor: dict[str, Any] = {'after': int(sent)}
    heard = 0
    deadline = clock() + timeout
    while (left := deadline - clock()) > 0:
        found, cursor = replace(server, wait=min(left, POLL_S)).since(sender, cursor)
        for m in found:
            said = PONG.match(m.body.strip())
            if said and said['id'] == sent:
                heard += 1
                emit(f'pong from {said["session"]} on {said["machine"] or "?"}', flush=True)
    if heard:
        return 0
    emit(f'no pong to c{sent} in {timeout:.0f} s: no hearer holding {to} read the server -- `mail who`', err=True)
    return 1


def _who(transport: MailTransport, *, as_json: bool) -> int:
    from dev_lab.dev._forgefeed_hear import ledger_seats  # noqa: PLC0415 -- the hearer imports this module

    if _present(transport, as_json=as_json):
        return 0
    rows = who(transport, ledger_seats(), now=datetime.now(UTC))
    if as_json:
        emit(json.dumps(rows, indent=2))
        return 0
    for r in rows:
        emit(f'{r["seat"]:14s} {r["inbox"] or "(no inbox yet)":16s} {r["harness"] or "-":8s} {",".join(r["tasks"])}')
    return 0


def _run(
    transport: MailTransport,
    args: argparse.Namespace,
    *,
    seat: str,
    agent: str,
    stdin: str | None,
    sleep: Callable[[float], None],
    where: str,
) -> int:
    if args.verb == 'send':
        body = _body(args.body_file, stdin)
        harness = args.harness or agent
        sent = transport.send(args.to, body, sender=args.sender or seat, harness=harness, reply_to=args.reply_to)
        emit(f'sent c{sent} to {args.to}')
        return 0
    if args.verb == 'inbox':
        return _inbox(transport, args.seat or seat, where=where, follow=args.follow, sleep=sleep)
    if args.verb == 'status':
        return _status(transport, args.id)
    if args.verb == 'ping':
        return _ping(transport, args.to, sender=args.sender or seat, harness=agent, timeout=args.timeout,
                     clock=time.monotonic)  # fmt: skip
    return _who(transport, as_json=args.json)


def main(
    argv: Sequence[str] | None = None,
    *,
    client: Client | None = None,
    env: Mapping[str, str] | None = None,
    stdin: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
    server: str | None = None,
) -> int:
    """Run one verb (:data:`USAGE`); 2 with the usage on a call matching none, or a refusal naming its door."""
    words = list(sys.argv[1:] if argv is None else argv)
    if not words or words[0] not in VERBS:
        emit(USAGE, err=True)
        return 2
    args = _parser().parse_args(words)
    found = context(env)  # the ONE environment read: the harness entry (ENV-IS-READ-ONCE)
    seat = found.seat
    if args.verb in {'send', 'ping'} and not (args.sender or seat):
        return _refuse('from')
    if args.verb == 'inbox' and not (args.seat or seat):
        return _refuse('seat')
    if client is None:
        client = client_for(Path.cwd(), repo=args.repo)
    try:
        transport = transport_for(client, GiteaMailbox(client), server=server)
        return _run(
            transport, args, seat=seat, agent=found.agent, stdin=stdin, sleep=sleep, where=client.forge.identity
        )
    except MailRefused as refused:
        emit(f'MAIL REFUSED by the server mailbox: {refused}', err=True)
        return 1
    except ForgeCallFailed as failed:
        emit(f'MAIL REFUSED: {failed} -- door: run from a checkout of the family repository, or --repo R', err=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

# addressed mail between seats and sessions: devlab-host slice 1 transport (PROPOSED)
__provenance__ = ('original',)

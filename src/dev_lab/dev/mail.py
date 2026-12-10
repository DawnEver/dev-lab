"""MAIL (PROPOSED, toolchain 2026-12-10): any session, harness or machine sends addressed mail to a seat or session.

The devlab host's messaging surface (``docs-src/dev/devlab-host.md``). The CLI and the hearer speak only to a
:class:`MailTransport`; which one carries the mail is not theirs to know. Slice 1 ships :class:`GiteaMailbox`: each
addressee (a seat of the task ledger, or a session id) has ONE inbox issue, labeled :data:`MAILBOX` and titled
``inbox: <NAME>``, opened on the first send; each message is one comment on it whose first line is its head
``[<from> -> <to> · <harness>]`` (:func:`head`), which :func:`dev_lab.dev.forum.seat_of` reads as its sender. Every
write goes through the ONE forge client (:func:`~dev_lab.dev.forgeclient.client_for`) and its journaled write door.
With ``[mail] server`` declared, the forge-a1 server mailbox (:mod:`dev_lab.dev.mailserver`) is the primary transport
and this one its fallback, used only while the server is unreachable (:func:`~dev_lab.dev.mailserver.transport_for`);
``who`` then reads the server's presence and ``inbox --follow`` long-polls it.

* ``send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S] [--harness H] [--repo R]`` -- post it;
  the sender is ``--from``, else ``$LAB_SEAT`` (:data:`SEAT_ENV`); prints the message id.
* ``inbox [--seat S] [--follow] [--repo R]`` -- each new message to S printed WHOLE with its id, sender, addressee,
  harness and time, once (a machine-local cursor); ``--follow`` keeps polling (:data:`POLL_S`): the door of a harness
  with no hook (codex, agy).
* ``who [--repo R] [--json]`` -- who is addressable: each ledger seat with its tasks, its inbox, and the harness its
  last message declared.

A Claude session needs no polling: the machine hearer (:func:`dev_lab.dev._forgefeed_hear.hear_mailbox`) delivers
each message to the inbox of every session whose subscribed tasks hold the addressed seat (or whose id it is), whole,
and the session's hooks show it on its next turn.
"""

from __future__ import annotations

import argparse
import json
import os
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

from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.forgethreads import feed_dir, read_json
from dev_lab.dev.issuecomments import IssueComment, issue_comments
from dev_lab.dev.mailserver import FallbackTransport, MailRefused, MailUnreachable, transport_for
from dev_lab.dev.mailtransport import MailTransport, Message

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['MAILBOX', 'GiteaMailbox', 'head', 'inbox_once', 'main', 'parse_head', 'who']

#: The label every inbox issue carries: how the hearer and :meth:`GiteaMailbox.inbox` find them.
MAILBOX: Final = 'seat-inbox'
#: An inbox issue's title prefix; the addressee follows it.
TITLE: Final = 'inbox: '
#: The env var naming the seat a shell speaks as when ``--from`` / ``--seat`` is not given.
SEAT_ENV: Final = 'LAB_SEAT'
#: A message's head: ``[<from> -> <to> · <harness>]`` and an optional `` re: c<id>``.
HEAD: Final = re.compile(r'^\[(?P<frm>[^\]\n]+?) -> (?P<to>[^\]\n]+?) · (?P<harness>[^\]\n]+)\](?: re: c(?P<re>\d+))?')
#: The poll period of ``inbox --follow`` over Gitea alone; over the server it is the long-poll's wait instead.
POLL_S: Final = 30.0
#: How far back ``who`` looks for each seat's last message.
WHO_HOURS: Final = 72.0
#: Message ids kept beside a cursor (the ``since`` boundary is inclusive).
SEEN_KEEP: Final = 500
USAGE: Final = (
    'usage: python -m dev_lab.dev.mail send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S]'
    ' [--harness H] [--repo R] | inbox [--seat S] [--follow] [--repo R] | who [--repo R] [--json]'
)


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


def harness_of(env: Mapping[str, str]) -> str:
    """The harness this process runs under, read from the variables each one sets; ``shell`` when none."""
    if env.get('CLAUDECODE'):
        return 'claude'
    if any(k.startswith('CODEX_') for k in env):
        return 'codex'
    if any(k.startswith(('ANTIGRAVITY', 'AGY_')) for k in env):
        return 'agy'
    return 'shell'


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
        number = self.inbox(to, create=True)
        assert number is not None  # noqa: S101 -- create=True always answers a number
        posted = self.client.issue_comment(number, f'{head(sender, to, harness, reply_to)}\n\n{body.rstrip()}\n')
        return str(posted.id)

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        """Comments on *to*'s inbox past *cursor* (``since`` and the ids seen at it); none without an inbox."""
        number = self.inbox(to, create=False)
        if number is None:
            return [], dict(cursor)
        stamp, seen = str(cursor.get('since') or ''), {str(s) for s in cursor.get('seen') or []}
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
    for sub in (s, i, w):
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
        emit(f'{r["seat"] or "-":14s} {r["session"]:38s} {r["harness"] or "-":8s} {r["machine"]} ({r["age_s"]:.0f} s)')
    return True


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
    env: Mapping[str, str],
    stdin: str | None,
    sleep: Callable[[float], None],
    where: str,
) -> int:
    if args.verb == 'send':
        body = _body(args.body_file, stdin)
        harness = args.harness or harness_of(env)
        sent = transport.send(args.to, body, sender=args.sender or seat, harness=harness, reply_to=args.reply_to)
        emit(f'sent c{sent} to {args.to}')
        return 0
    if args.verb == 'inbox':
        return _inbox(transport, args.seat or seat, where=where, follow=args.follow, sleep=sleep)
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
    if not words or words[0] not in {'send', 'inbox', 'who'}:
        emit(USAGE, err=True)
        return 2
    args = _parser().parse_args(words)
    env = os.environ if env is None else env
    seat = env.get(SEAT_ENV, '')
    if args.verb == 'send' and not (args.sender or seat):
        return _refuse('from')
    if args.verb == 'inbox' and not (args.seat or seat):
        return _refuse('seat')
    if client is None:
        from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 -- the one forge client

        client = client_for(Path.cwd(), repo=args.repo)
    try:
        transport = transport_for(client, GiteaMailbox(client), server=server)
        return _run(transport, args, seat=seat, env=env, stdin=stdin, sleep=sleep, where=client.forge.identity)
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

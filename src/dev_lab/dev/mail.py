"""MAIL (PROPOSED, toolchain 2026-12-10): any session, harness or machine sends addressed mail to a seat or session.

The devlab host's messaging surface (``docs-src/dev/devlab-host.md``). The CLI and the hearer speak only to a
:class:`MailTransport`; which one carries the mail is not theirs to know. With a host of the config source serving
``[ops.mail]``, the forge-a1 server mailbox (:mod:`dev_lab.dev.mailserver`) is the primary transport and the Gitea
inbox issues (:mod:`dev_lab.dev.mailgitea`) its fallback, used only while the server is unreachable
(:func:`~dev_lab.dev.mailserver.transport_for`); ``who`` then reads the server's presence and ``inbox --follow``
long-polls it. Without one, Gitea alone carries it.

* ``send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S] [--harness H] [--repo R]`` -- post it;
  the sender is ``--from``, else ``$LAB_SEAT`` (:data:`SEAT_ENV`); prints the message id.
  The machine's resident hearer posts it (:mod:`dev_lab.dev.mailpost`); without one, or with ``--repo``, it posts
  itself.
* ``inbox [--seat S] [--follow | --again <id>...] [--repo R]`` -- each new message to S printed WHOLE with its id,
  sender, addressee, harness and time, once (a machine-local cursor); ``--follow`` keeps polling (:data:`POLL_S`): the
  door of a harness with no hook (codex, agy). ``--again`` (PROPOSED) prints messages already printed; the cursor stays.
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
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import mailpost, native_session
from dev_lab.dev.harness import SEAT_ENV, context

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['main']

#: How long ``ping`` waits for pongs by default (s): a hearer ticks about once a minute.
PING_WAIT_S: Final = 90.0
USAGE: Final = (
    'usage: python -m dev_lab.dev.mail send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S]'
    ' [--harness H] [--repo R] | inbox [--seat S] [--follow | --again <id>...] [--repo R] | who [--repo R] [--json]'
    ' | status <id> [--repo R] | ping <seat|session> [--timeout S] [--from S] [--repo R]'
)
VERBS: Final = frozenset({'send', 'inbox', 'who', 'status', 'ping'})


def _message_id(word: str) -> str:
    if not re.fullmatch(r'c?\d+', word):
        msg = f'{word!r} is no message id: the number `inbox` printed it under, as c850'
        raise argparse.ArgumentTypeError(msg)
    return word.lstrip('c')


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
    read = i.add_mutually_exclusive_group()
    read.add_argument('--follow', action='store_true')
    read.add_argument('--again', nargs='+', type=_message_id, default=[], metavar='ID')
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


def _session(env: Mapping[str, str] | None) -> str:
    """The sending session, so its hearer knows the seat it is; ``''`` outside a harness."""
    try:
        return native_session.session_of(env)
    except ValueError:
        return ''


def _handed_over(message: Mapping[str, str]) -> int | None:
    """The exit code of a send the hearer posted; ``None`` when this process must post it."""
    try:
        said = mailpost.hand_over(message)
    except mailpost.Unanswered as lost:
        emit(f'MAIL UNKNOWN: {lost} -- door: `mail inbox --seat {message["to"]}` shows whether it is there', err=True)
        return 1
    if said is None:
        return None
    if refused := said.get('refused'):
        emit(f'MAIL REFUSED by the server mailbox: {refused}', err=True)
        return 1
    emit(f'sent c{said["id"]} to {message["to"]}')
    return 0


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
    named = args.seat if args.verb == 'inbox' else args.sender if args.verb in {'send', 'ping'} else ''
    seat, agent, body = named or found.seat, found.agent, ''
    if args.verb in {'send', 'ping', 'inbox'} and not seat:
        return _refuse('seat' if args.verb == 'inbox' else 'from')
    if args.verb == 'send':
        agent, body = args.harness or agent, _body(args.body_file, stdin)
        row = {'to': args.to, 'body': body, 'sender': seat, 'harness': agent, 'reply_to': args.reply_to,
               'session': _session(env)}  # fmt: skip
        if client is None and server is None and not args.repo and (code := _handed_over(row)) is not None:
            return code
    from dev_lab.dev import mailverbs  # noqa: PLC0415 -- the forge client's imports, which a handed-over send skips

    return mailverbs.run(args, seat=seat, agent=agent, body=body, client=client, sleep=sleep, server=server)


if __name__ == '__main__':
    raise SystemExit(main())

# addressed mail between seats and sessions: devlab-host slice 1 transport (PROPOSED)
__provenance__ = ('original',)

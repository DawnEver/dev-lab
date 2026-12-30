"""MAIL (PROPOSED, toolchain 2026-12-10): any session, harness or machine sends addressed mail to a seat or session.

The devlab host's messaging surface (``docs-src/dev/devlab-host.md``). The CLI and the hearer speak only to a
:class:`MailTransport`; which one carries the mail is not theirs to know. With a host of the config source serving
``[ops.mail]``, the forge-a1 server mailbox (:mod:`dev_lab.dev.mailserver`) is the primary transport and the Gitea
inbox issues (:mod:`dev_lab.dev.mailgitea`) its fallback, used only while the server is unreachable
(:func:`~dev_lab.dev.mailserver.transport_for`); ``who`` then reads the server's presence and ``inbox --follow``
long-polls it. Without one, Gitea alone carries it.

* ``send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S] [--harness H] [--repo R]`` -- post it;
  the sender is ``--from``, else ``$LAB_SEAT`` (:data:`SEAT_ENV`); prints the message id.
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
import json
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.compute.durable import durable_text
from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgethreads import feed_dir, read_json
from dev_lab.dev.harness import SEAT_ENV, context
from dev_lab.dev.mailgitea import GiteaMailbox
from dev_lab.dev.mailserver import FallbackTransport, MailRefused, MailUnreachable, ServerTransport, transport_for
from dev_lab.dev.mailtransport import MailTransport, Message

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['PING', 'again', 'inbox_once', 'is_ping', 'is_pong', 'main', 'pong', 'who']

#: The poll period of ``inbox --follow`` over Gitea alone; over the server it is the long-poll's wait instead.
POLL_S: Final = 30.0
#: A ping's whole body: the hearer answers it with :func:`pong` instead of delivering it.
PING: Final = 'ping'
#: A pong's whole body: ``pong <ping id> session=<sid> machine=<host>``.
PONG: Final = re.compile(r'^pong (?P<id>\d+) session=(?P<session>\S+) machine=(?P<machine>\S*)$')
#: How long ``ping`` waits for pongs by default (s): a hearer ticks about once a minute.
PING_WAIT_S: Final = 90.0
USAGE: Final = (
    'usage: python -m dev_lab.dev.mail send <seat|session> --body-file <path|-> [--reply-to <id>] [--from S]'
    ' [--harness H] [--repo R] | inbox [--seat S] [--follow | --again <id>...] [--repo R] | who [--repo R] [--json]'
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


def again(transport: MailTransport, name: str, ids: Sequence[str]) -> dict[str, Message]:
    """The messages *ids* (``c850`` or ``850``) of *name*'s mail, by id, read or not; this machine's cursor stays."""
    wanted = {one.lstrip('c') for one in ids}
    found: dict[str, Message] = {}
    cursor: dict[str, Any] = {'server': {'after': min(map(int, wanted)) - 1}}
    while wanted - set(found):
        page, cursor = transport.since(name, cursor)
        if not page:
            break
        found.update({m.id: m for m in page if m.id in wanted})
    return found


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


def _again(transport: MailTransport, name: str, ids: Sequence[str]) -> int:
    found = again(transport, name, ids)
    for one in ids:
        if one in found:
            emit(found[one].rendered())
    if missing := [f'c{one}' for one in ids if one not in found]:
        emit(f'{", ".join(missing)}: no message to {name} -- door: name its addressee with --seat <S>', err=True)
        return 1
    return 0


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
    if args.verb == 'inbox' and args.again:
        return _again(transport, args.seat or seat, args.again)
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

"""The verbs of :mod:`dev_lab.dev.mail` that speak to a transport themselves: read, wait, ask who hears, post alone.

They load the forge client and its credential, which a send handed to the resident hearer needs none of
(:mod:`dev_lab.dev.mailpost`); so the entry point loads this module only when a verb needs it.
"""

from __future__ import annotations

import argparse
import json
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
from dev_lab.dev.mailgitea import GiteaMailbox
from dev_lab.dev.mailserver import FallbackTransport, MailRefused, MailUnreachable, ServerTransport, transport_for
from dev_lab.dev.mailtransport import PING, PONG, MailTransport, Message

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['again', 'inbox_once', 'run', 'who']

#: The poll period of ``inbox --follow`` over Gitea alone; over the server it is the long-poll's wait instead.
POLL_S: Final = 30.0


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


def _told(
    transport: MailTransport, args: argparse.Namespace, *, seat: str, agent: str, body: str, where: str,
    sleep: Callable[[float], None],
) -> int:  # fmt: skip
    match args.verb:
        case 'send':
            sent = transport.send(args.to, body, sender=seat, harness=agent, reply_to=args.reply_to)
            emit(f'sent c{sent} to {args.to}')
            code = 0
        case 'inbox' if args.again:
            code = _again(transport, seat, args.again)
        case 'inbox':
            code = _inbox(transport, seat, where=where, follow=args.follow, sleep=sleep)
        case 'status':
            code = _status(transport, args.id)
        case 'ping':
            code = _ping(transport, args.to, sender=seat, harness=agent, timeout=args.timeout, clock=time.monotonic)
        case _:
            code = _who(transport, as_json=args.json)
    return code


def run(
    args: argparse.Namespace,
    *,
    seat: str,
    agent: str,
    body: str,
    client: Client | None,
    sleep: Callable[[float], None],
    server: str | None,
) -> int:
    """Run the parsed verb *args* for *seat*; *body* is the message of a ``send``. 1 on a refusal, naming its door."""
    if client is None:
        client = client_for(Path.cwd(), repo=args.repo)
    try:
        transport = transport_for(client, GiteaMailbox(client), server=server)
        return _told(transport, args, seat=seat, agent=agent, body=body, where=client.forge.identity, sleep=sleep)
    except MailRefused as refused:
        emit(f'MAIL REFUSED by the server mailbox: {refused}', err=True)
        return 1
    except ForgeCallFailed as failed:
        emit(f'MAIL REFUSED: {failed} -- door: run from a checkout of the family repository, or --repo R', err=True)
        return 1


# addressed mail between seats and sessions: devlab-host slice 1 transport (PROPOSED)
__provenance__ = ('original',)

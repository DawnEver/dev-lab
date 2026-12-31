"""The machine hearer's mail, heard beside its tick and never behind it (SERVER MAIL, toolchain B161, D267).

One thread of the hearer beats this machine's sessions on the mail server and reads every addressee, each
:data:`EVERY_S` (:func:`beside`); between two such passes ONE request held open on the server is the machine's bell
(:func:`answer_bell`): a message is delivered when it is sent, not at the next pass (toolchain D298). The tick of
:mod:`dev_lab.dev.forgefeed` reads the repositories and does its duties meanwhile. Measured 2026-12-27 on a loaded
box: one tick took 14 minutes, 4.5 of them the pull requests and 8.5 a census of scratch folders, so mail heard once
a tick came a quarter of an hour late and the server took the machine's sessions for gone.

THIS THREAD ALONE hears the server, so its cursors have one writer. A pass that fails is one line on the hearer's
stderr and the next pass asks again; it never ends the thread, and never the hearer.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
import traceback
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import mailpost, mailserver, sessionfeed, sessionlive
from dev_lab.dev._forgefeed_hear import addressees, hear_server, ledger_seats, session_seats
from dev_lab.dev.forgefailure import ForgeCallFailed

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Mapping

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = ['EVERY_S', 'answer_bell', 'beside', 'hear_mail', 'post_for_senders']

#: The time between two whole passes: well inside the presence the server keeps of a session.
EVERY_S: Final = 60.0
#: How long one request of the bell is held open.
BELL_S: Final = 20.0
#: How often the hearer looks for a message a session hands over: one listing of an empty folder.
POST_LOOK_S: Final = 0.02
#: How long the end of a hearer waits for the pass in flight.
_ENDS_S: Final = 10.0


def hear_mail(clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> list[tuple[str, str]]:
    """Beat this machine's sessions on the declared mail server and deliver its new mail; what was, none undeclared."""
    if (server := _server(clients, forges)) is None:
        return []
    held, host = _held(), socket.gethostname()
    mailserver.heartbeat(server, held, harness='claude', machine=host, hears='server')
    return hear_server(server, held, machine=host)


def _server(clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> mailserver.ServerTransport | None:
    return mailserver.server_for(clients, sorted(set(forges), key=lambda f: f.identity))


def _held() -> dict[str, set[str]]:
    """Each LIVE session here -> its seats: only they are there, and only they are handed mail."""
    subs = sessionfeed.subscribers()
    live = sessionlive.live(subs)
    return session_seats({s: sub for s, sub in subs.items() if s in live}, ledger_seats())


def answer_bell(clients: Callable[[Forge], Client], forges: Iterable[Forge], after: int, *, wait: float) -> int:
    """Hold one request until mail past id *after* names a session here, and deliver it; the newest id seen.

    Where nothing is declared or nobody listens, *wait* passes and *after* stays.
    """
    server, held = _server(clients, forges), _held()
    if server is None or not held:
        time.sleep(wait)
        return after
    rung = replace(server, wait=wait).newest(addressees(held), after)
    if rung:
        hear_server(server, held, machine=socket.gethostname(), only=rung)
    return max([after, *rung.values()])


def _claim(row: Mapping[str, str]) -> None:
    """The session that sent *row* is the seat it sent it as; a message is sent whether or not that could be kept."""
    if (session := row.get('session', '')) and row['sender'] != session:
        try:
            sessionfeed.subscribe(session, seats=[row['sender']])
        except (OSError, ValueError) as unkept:
            emit(f'mail post: the seat of {session} is not kept: {unkept}', err=True)


def post_for_senders(
    clients: Callable[[Forge], Client], forges: Callable[[], Iterable[Forge]], ended: threading.Event
) -> None:
    """Post what this machine's sessions hand over (:mod:`dev_lab.dev.mailpost`) until *ended*, saying it is live."""
    server: mailserver.ServerTransport | None = None

    def post(row: Mapping[str, str]) -> str:
        nonlocal server
        if server is None and (found := _server(clients, forges())) is not None:
            server = replace(found, connect=mailserver.KeptLine(found.connect))
        if server is None:
            msg = 'no host serves [ops.mail]'
            raise OSError(msg)
        try:
            sent = server.send(row['to'], row['body'], sender=row['sender'], harness=row['harness'],
                               reply_to=row['reply_to'])  # fmt: skip
        except OSError, ValueError:
            server = None  # its address or credential may have moved: the next message asks again
            raise
        _claim(row)
        return sent

    beaten = 0.0
    while not ended.wait(POST_LOOK_S):
        try:
            if (now := time.monotonic()) - beaten >= 1.0:
                mailpost.beat()
                mailpost.sweep()
                beaten = now
            mailpost.post_waiting(post)
        except OSError as failed:
            emit(f'mail post: {failed}', err=True)
            ended.wait(EVERY_S)


@contextlib.contextmanager
def beside(
    clients: Callable[[Forge], Client],
    forges: Callable[[], Iterable[Forge]],
    *,
    on: bool,
    every_s: float = EVERY_S,
) -> Generator[None]:
    """Hear mail in a thread of its own while the block runs; nothing is heard unless *on* (this is the hearer)."""
    ended = threading.Event()

    def passes() -> None:
        due, after = 0.0, 0
        while not ended.is_set():
            try:
                if (now := time.monotonic()) >= due:
                    hear_mail(clients, forges())
                    due = now + every_s
                after = answer_bell(clients, forges(), after, wait=max(0.0, min(BELL_S, due - time.monotonic())))
                continue
            except (ForgeCallFailed, OSError, ValueError) as failed:
                emit(f'server mail: {str(failed).splitlines()[0]}', err=True)
            except RuntimeError, LookupError, TypeError, AttributeError:  # a defect: said whole, and hearing goes on
                emit(f'server mail: {traceback.format_exc()}', err=True)
            ended.wait(every_s)

    threads = [
        threading.Thread(target=passes, daemon=True, name='forgefeed-mail'),
        threading.Thread(target=post_for_senders, args=(clients, forges, ended), daemon=True, name='forgefeed-post'),
    ]
    for thread in threads if on else ():
        thread.start()
    try:
        yield
    finally:
        ended.set()
        for thread in threads if on else ():
            thread.join(_ENDS_S)


# ORIGINAL: 2026-12-27, mail waited behind a 14-minute tick
__provenance__ = ('original',)

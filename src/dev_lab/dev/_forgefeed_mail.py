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

from dev_lab.dev import mailserver, sessionfeed
from dev_lab.dev._forgefeed_hear import addressees, hear_server, ledger_seats, session_seats
from dev_lab.dev.forgefailure import ForgeCallFailed

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = ['EVERY_S', 'answer_bell', 'beside', 'hear_mail']

#: The time between two whole passes: well inside the presence the server keeps of a session.
EVERY_S: Final = 60.0
#: How long one request of the bell is held open.
BELL_S: Final = 20.0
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
    return session_seats(sessionfeed.subscribers(), ledger_seats())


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

    thread = threading.Thread(target=passes, daemon=True, name='forgefeed-mail')
    if on:
        thread.start()
    try:
        yield
    finally:
        ended.set()
        if on:
            thread.join(_ENDS_S)


# ORIGINAL: 2026-12-27, mail waited behind a 14-minute tick
__provenance__ = ('original',)

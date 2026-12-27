"""The machine hearer's mail, heard beside its tick and never behind it (SERVER MAIL, toolchain B161, D267).

One thread of the hearer beats this machine's sessions on the mail server and delivers what waits there, every
:data:`EVERY_S` (:func:`beside`); the tick of :mod:`dev_lab.dev.forgefeed` reads the repositories and does its duties
meanwhile. Measured 2026-12-27 on a loaded box: one tick took 14 minutes, 4.5 of them the pull requests and 8.5 a
census of scratch folders, so mail heard once a tick came a quarter of an hour late and the server took the machine's
sessions for gone.

THIS THREAD ALONE hears the server, so its cursors have one writer. A pass that fails is one line on the hearer's
stderr and the next pass asks again; it never ends the thread, and never the hearer.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import traceback
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import mailserver, sessionfeed
from dev_lab.dev._forgefeed_hear import hear_server, ledger_seats, session_seats
from dev_lab.dev.forgefailure import ForgeCallFailed

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = ['EVERY_S', 'beside', 'hear_mail']

#: The pause between two passes: well inside the presence the server keeps of a session, and what mail waits at most.
EVERY_S: Final = 60.0
#: How long the end of a hearer waits for the pass in flight.
_ENDS_S: Final = 10.0


def hear_mail(clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> list[tuple[str, str]]:
    """Beat this machine's sessions on the declared mail server and deliver its new mail; what was, none undeclared."""
    declared = sorted(set(forges), key=lambda f: f.identity)
    if (server := mailserver.server_for(clients, declared)) is None:
        return []
    held, host = session_seats(sessionfeed.subscribers(), ledger_seats()), socket.gethostname()
    mailserver.heartbeat(server, held, harness='claude', machine=host, hears='server')
    return hear_server(server, held, machine=host)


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
        while not ended.is_set():
            try:
                hear_mail(clients, forges())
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

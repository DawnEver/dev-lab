"""MAIL TRANSPORT (PROPOSED, toolchain 2026-12-10): the one interface addressed mail is carried through.

The CLI (``dev_lab.dev.mail``) and the hearer speak only to a :class:`MailTransport`; which one carries the mail --
the forge-a1 server mailbox (:class:`dev_lab.dev.mailserver.ServerTransport`, primary) or the Gitea inbox issues
(slice 1's ``GiteaMailbox``, fallback) -- is not theirs to know. A :class:`Message` is what every transport answers.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Protocol

__all__ = ['PING', 'PONG', 'PREFIX', 'MailTransport', 'Message', 'is_ping', 'is_pong', 'pong']

#: The prefix every path of the server mailbox sits under; a client's base URL is ``https://<[ops.mail] site>`` + it.
PREFIX: Final = '/dev-lab'
#: A ping's whole body: the hearer answers it with :func:`pong` instead of delivering it.
PING: Final = 'ping'
#: A pong's whole body: ``pong <ping id> session=<sid> machine=<host>``.
PONG: Final = re.compile(r'^pong (?P<id>\d+) session=(?P<session>\S+) machine=(?P<machine>\S*)$')


def is_ping(body: str) -> bool:
    """Whether *body* is a ping (:data:`PING`)."""
    return body.strip() == PING


def pong(ping_id: str, *, session: str, machine: str) -> str:
    """The hearer's answer to ping *ping_id* from *session* on *machine* (:data:`PONG`)."""
    return f'pong {ping_id} session={session} machine={machine}'


def is_pong(body: str) -> bool:
    """Whether *body* is a pong (:data:`PONG`)."""
    return PONG.match(body.strip()) is not None


@dataclass(frozen=True)
class Message:
    """One message: its id, sender, addressee, the sender's harness, when, its whole body, and what it answers.

    ``origin`` names where a message was first written when that is not the transport answering it: the server marks
    a message it ingested from the Gitea fallback ``gitea:<comment id>``, so a reader that saw it there skips it.
    """

    id: str
    sender: str
    to: str
    harness: str
    at: str
    body: str
    reply_to: str = ''
    origin: str = ''

    def rendered(self) -> str:
        """The message WHOLE under one line naming its id, sender, addressee, harness and time."""
        said = f'#### c{self.id} from {self.sender} to {self.to} ({self.harness}) at {self.at}'
        return said + (f' re: c{self.reply_to}' if self.reply_to else '') + '\n' + self.body.rstrip()


class MailTransport(Protocol):
    """What carries mail: the CLI and the hearer speak only to this."""

    def send(self, to: str, body: str, *, sender: str, harness: str, reply_to: str = '') -> str:
        """Post *body* to *to*; the message id."""
        ...

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        """Messages to *to* past *cursor* (opaque, ``{}`` at first), oldest first, and the cursor past them."""
        ...

    def addressees(self) -> dict[str, str]:
        """Every addressee holding an inbox -> where it lives."""
        ...

    def harnesses(self, now: datetime) -> dict[str, str]:
        """Each sender heard recently -> the harness its last message declared."""
        ...


# the one interface every mail transport implements: devlab-host messaging (PROPOSED)
__provenance__ = ('original',)

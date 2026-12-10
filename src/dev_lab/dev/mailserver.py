"""THE SERVER MAILBOX CLIENT (PROPOSED, toolchain 2026-12-10): mail over forge-a1 first, Gitea only when it is down.

:class:`ServerTransport` is a :class:`~dev_lab.dev.mailtransport.MailTransport` over the server mailbox
(:mod:`dev_lab.ops.mailserve`) at the family's ``[mail] server`` URL (:func:`server_url`), through the forge
client's connection door (:func:`~dev_lab.dev.forge.forge_transport`: HTTPS with the system trust store, plain
HTTP only to loopback) and presenting the forge client's own token -- the server checks it against Gitea.
:class:`FallbackTransport` puts it first and slice 1's Gitea inbox issues second, used ONLY while the server is
unreachable (:class:`MailUnreachable`); a refusal is never a reason to fall back. The server ingests the fallback
inboxes on recovery and marks each message ``origin = gitea:<id>``, so a reader that saw it on Gitea skips it.
:func:`heartbeat` is the machine hearer's presence beat (``POST /presence`` per live session).
"""

from __future__ import annotations

import http.client
import json
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.config import section

from dev_lab.dev.forge import forge_transport
from dev_lab.dev.mailtransport import MailTransport, Message

if TYPE_CHECKING:
    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = [
    'FallbackTransport', 'MailRefused', 'MailUnreachable', 'ServerTransport', 'beat_tick', 'heartbeat', 'server_url',
    'transport_for',
]  # fmt: skip

#: The ``[mail]`` key (family file) naming the server mailbox's base URL, e.g. ``https://<forge-a1 site>/dev-lab``.
SERVER_KEY: Final = 'server'
#: How many Gitea message ids a fallback cursor remembers (to skip their ingested copies on the server).
SEEN_KEEP: Final = 500
_SERVER_DOWN: Final = frozenset({502, 503, 504})


class MailUnreachable(OSError):
    """The server mailbox could not be reached (or its front answered that it is down): the fallback's cue."""


class MailRefused(ValueError):
    """The server mailbox answered and refused the call; its message names the cause and the door."""


def server_url() -> str:
    """The family's ``[mail] server`` URL; empty when none is declared (then Gitea alone carries mail)."""
    return str(section('mail').get(SERVER_KEY) or '').rstrip('/')


def _message(row: Mapping[str, Any]) -> Message:
    return Message(str(row['id']), str(row['sender']), str(row['to']), str(row['harness']), str(row['at']),
                   str(row['body']), str(row.get('reply_to') or ''), str(row.get('origin') or ''))  # fmt: skip


@dataclass(frozen=True)
class ServerTransport:
    """The server mailbox at *base* (``https://host/dev-lab``), authenticated by the forge *token*."""

    base: str
    token: str
    connect: Callable[[str, float], http.client.HTTPConnection] = forge_transport
    timeout: float = 15.0
    #: Seconds a ``since`` read long-polls the server for a first message (0: answer at once).
    wait: float = 0.0

    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None, *, query: str = '') -> Any:  # noqa: ANN401 -- JSON
        """One call to ``<base>/<path>``; :class:`MailUnreachable` when it cannot answer, :class:`MailRefused`."""
        parts = urllib.parse.urlsplit(self.base)
        target = f'{parts.path.rstrip("/")}/{path}' + (f'?{query}' if query else '')
        data = json.dumps(dict(body)).encode() if body is not None else None
        headers = {'Authorization': f'token {self.token}', 'Content-Type': 'application/json'}
        try:
            conn = self.connect(parts.netloc, self.timeout + self.wait)
            try:
                conn.request(method, target, body=data, headers=headers)
                answer = conn.getresponse()
                payload = answer.read()
            finally:
                conn.close()
        except (OSError, http.client.HTTPException) as failed:
            msg = f'the mail server {self.base} is unreachable: {type(failed).__name__}: {failed}'
            raise MailUnreachable(msg) from failed
        if answer.status in _SERVER_DOWN:
            msg = f'the mail server {self.base} is down ({answer.status} from its front)'
            raise MailUnreachable(msg)
        found: Any = json.loads(payload or b'{}') if payload.strip()[:1] in {b'{', b'['} else {}
        if answer.status != 200:  # noqa: PLR2004 -- HTTP OK
            said = str(cast('dict[str, Any]', found).get('error') or '') if isinstance(found, dict) else ''
            msg = f'{method} {target}: {answer.status} {said or payload[:200].decode("utf-8", "replace")}'
            raise MailRefused(msg)
        return found

    def send(self, to: str, body: str, *, sender: str, harness: str, reply_to: str = '') -> str:
        """``POST /mail``; the message id."""
        row = {'to': to, 'body': body, 'sender': sender, 'harness': harness, 'reply_to': reply_to.lstrip('c')}
        return str(self.call('POST', 'mail', row)['id'])

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        """``GET /mail`` past ``cursor['after']``: whole messages, oldest first, and the cursor past them."""
        query = urllib.parse.urlencode({'to': to, 'after': int(cursor.get('after') or 0), 'wait': self.wait})
        found = self.call('GET', 'mail', query=query)
        return [_message(row) for row in found['messages']], {'after': int(found['cursor'])}

    def presence(self) -> dict[str, Any]:
        """``GET /presence``: live sessions, addressees holding mail, recent senders' harnesses."""
        return dict(self.call('GET', 'presence'))

    def addressees(self) -> dict[str, str]:
        """Every addressee the server log holds mail for."""
        return dict(self.presence()['addressees'])

    def harnesses(self, now: datetime) -> dict[str, str]:  # noqa: ARG002 -- the server keeps its own window
        """Each recent sender -> the harness its last message declared (the server's window)."""
        return dict(self.presence()['harnesses'])

    def beat(self, session: str, *, seat: str, harness: str, machine: str) -> None:
        """``POST /presence``: *session* is live here."""
        self.call('POST', 'presence', {'session': session, 'seat': seat, 'harness': harness, 'machine': machine})


@dataclass(frozen=True)
class FallbackTransport:
    """*primary* (the server) first; *fallback* (Gitea) only while *primary* is unreachable."""

    primary: ServerTransport
    fallback: MailTransport

    def send(self, to: str, body: str, *, sender: str, harness: str, reply_to: str = '') -> str:
        """Send through the server; through Gitea only when the server is unreachable."""
        try:
            return self.primary.send(to, body, sender=sender, harness=harness, reply_to=reply_to)
        except MailUnreachable:
            return self.fallback.send(to, body, sender=sender, harness=harness, reply_to=reply_to)

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        """The server's messages past ``cursor['server']``, skipping those already read on Gitea; Gitea when down."""
        held: list[Any] = list(cursor.get('gitea_seen') or [])
        seen = [str(s) for s in held]
        try:
            found, moved = self.primary.since(to, cursor.get('server') or {})
        except MailUnreachable:
            found, gitea = self.fallback.since(to, cursor.get('gitea') or {})
            seen = [*seen, *(f'gitea:{m.id}' for m in found)][-SEEN_KEEP:]
            return found, {**cursor, 'gitea': gitea, 'gitea_seen': seen}
        return [m for m in found if not m.origin or m.origin not in seen], {**cursor, 'server': moved}

    def addressees(self) -> dict[str, str]:
        """The server's addressees; Gitea's while the server is unreachable."""
        try:
            return self.primary.addressees()
        except MailUnreachable:
            return self.fallback.addressees()

    def harnesses(self, now: datetime) -> dict[str, str]:
        """The server's recent senders' harnesses; Gitea's while the server is unreachable."""
        try:
            return self.primary.harnesses(now)
        except MailUnreachable:
            return self.fallback.harnesses(now)


def transport_for(client: Client, gitea: MailTransport, *, server: str | None = None) -> MailTransport:
    """The transport the CLI and the hearer use: the server (*gitea* its fallback) when declared, else *gitea* alone.

    *gitea* is the Gitea inbox transport over the same *client* (``dev_lab.dev.mail.GiteaMailbox(client)``).
    """
    url = server_url() if server is None else server
    return FallbackTransport(ServerTransport(url, client.token), gitea) if url else gitea


def heartbeat(server: ServerTransport, seats: Mapping[str, set[str]], *, harness: str, machine: str) -> list[str]:
    """Beat each session of *seats* (session -> the seats its tasks hold) as live; the sessions beaten.

    A session holding several seats beats once per seat, so ``mail who`` lists it under each.
    """
    beaten: list[str] = []
    for session, held in sorted(seats.items()):
        for seat in sorted(held) or ['']:
            server.beat(session, seat=seat, harness=harness, machine=machine)
        beaten.append(session)
    return beaten


def beat_tick(
    clients: Callable[[Forge], Client],
    forges: Iterable[Forge],
    seats: Callable[[], Mapping[str, set[str]]],
    *,
    machine: str,
) -> list[str]:
    """The hearer's per-tick presence beat: each session *seats* names on the declared server (none: nothing read).

    The token presented is the forge client's for the repository on the server's own host (the Gitea the server
    checks tokens against).

    Raises:
        ValueError: a server is declared but no heard repository lives on its host (no token to present).

    """
    if not (url := server_url()):
        return []
    host = urllib.parse.urlsplit(url).netloc
    forge = next((f for f in forges if f.host == host), None)
    if forge is None:
        msg = f'[mail] server {url}: no repository under [repos] lives on {host} -- door: declare a checkout of one'
        raise ValueError(msg)
    return heartbeat(ServerTransport(url, clients(forge).token), seats(), harness='claude', machine=machine)


# the server mailbox client and its Gitea fallback: devlab-host messaging slice 2 (PROPOSED)
__provenance__ = ('original',)

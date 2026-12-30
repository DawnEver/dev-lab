"""THE SERVER MAILBOX CLIENT (PROPOSED, toolchain 2026-12-10): mail over forge-a1 first, Gitea only when it is down.

:class:`ServerTransport` is a :class:`~dev_lab.dev.mailtransport.MailTransport` over the server mailbox
(:mod:`dev_lab.ops.mailserve`) at the URL DERIVED from the config source -- the one host declaring ``[ops.mail]``,
``https://<its site>`` + :data:`~dev_lab.dev.mailtransport.PREFIX` (:func:`server_url`) -- through the forge
client's connection door (:func:`~dev_lab.dev.forge.forge_transport`: HTTPS with the system trust store, plain
HTTP only to loopback) and presenting the forge client's own token -- the server checks it against Gitea.
:class:`FallbackTransport` puts it first and slice 1's Gitea inbox issues second, used ONLY while the server is
unreachable (:class:`MailUnreachable`); a refusal is never a reason to fall back. The server ingests the fallback
inboxes on recovery and marks each message ``origin = gitea:<id>``, so a reader that saw it on Gitea skips it.
:func:`heartbeat` is the machine hearer's presence beat (``POST /presence`` per live session); the hearer reads the
server it names (:func:`server_for`) and delivers its mail unasked (:func:`dev_lab.dev._forgefeed_hear.hear_server`).
"""

from __future__ import annotations

import http.client
import json
import time
import tomllib
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.config import machine
from lab_commons.log import emit

from dev_lab.dev.devdeclared import OWN_TABLE
from dev_lab.dev.forge import forge_transport
from dev_lab.dev.forgeclient import stored_client
from dev_lab.dev.mailtransport import PREFIX, MailTransport, Message

if TYPE_CHECKING:
    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = [
    'FallbackTransport', 'KeptLine', 'MailRefused', 'MailUnreachable', 'ServerTransport', 'heartbeat', 'server_for',
    'server_url', 'transport_for',
]  # fmt: skip

#: How many Gitea message ids a fallback cursor remembers (to skip their ingested copies on the server).
SEEN_KEEP: Final = 500
#: How long an idle connection is kept (:class:`KeptLine`): well under the minutes a front holds one.
KEEP_S: Final = 60.0
_SERVER_DOWN: Final = frozenset({502, 503, 504})


class MailUnreachable(OSError):
    """The server mailbox could not be reached (or its front answered that it is down): the fallback's cue."""


class MailRefused(ValueError):
    """The server mailbox answered and refused the call; its message names the cause and the door."""


#: Said when no host of the config source serves the mailbox: the Gitea transport carries mail alone.
NO_SERVER: Final = 'mail: no host serves [ops.mail] in the config source; the Gitea inboxes carry mail alone'


def served_at(hosts: Path) -> str:
    """``https://<site>`` + :data:`PREFIX` of the one host file under *hosts* whose ``[ops.mail]`` names a site; ``''``.

    Raises:
        ValueError: two host files serve it (the client cannot tell which is the mailbox).

    """
    sites: dict[str, str] = {}
    for path in sorted(hosts.glob('*.toml')):
        try:
            table: Any = tomllib.loads(path.read_text(encoding='utf-8')).get('ops', {}).get('mail')
        except OSError, tomllib.TOMLDecodeError:
            continue
        if isinstance(table, dict) and (site := str(cast('dict[str, Any]', table).get('site') or '')):
            sites[path.stem] = site
    if len(sites) > 1:
        msg = f'[ops.mail] is served by {sorted(sites)}: one host serves the mailbox -- door: keep it on one host file'
        raise ValueError(msg)
    return next((f'https://{site}{PREFIX}' for site in sites.values()), '')


def server_url() -> str:
    """The mailbox URL derived from the config source clone this machine renders from (``[devhost] source``).

    ``''`` when the machine names no config source or no host there serves ``[ops.mail]``.
    """
    source = str(machine().get(OWN_TABLE, {}).get('source') or '')
    return served_at(Path(source) / 'hosts') if source else ''


def _message(row: Mapping[str, Any]) -> Message:
    return Message(str(row['id']), str(row['sender']), str(row['to']), str(row['harness']), str(row['at']),
                   str(row['body']), str(row.get('reply_to') or ''), str(row.get('origin') or ''))  # fmt: skip


class KeptLine:
    """A ``connect`` whose connection outlives its call: the next one skips the handshake (47 ms to 15, toolchain D298).

    For ONE thread. A connection idle past :data:`KEEP_S`, or one whose answer was not read whole, is made anew: the
    front closes an idle one after minutes, and a post into a closed connection could not be told from a lost answer.
    """

    def __init__(
        self,
        connect: Callable[[str, float], http.client.HTTPConnection] = forge_transport,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Connect through *connect*, once for as long as the connection serves."""
        self._connect, self._clock = connect, clock
        self._line: http.client.HTTPConnection | None = None
        self._answer: http.client.HTTPResponse | None = None
        self._host, self._used = '', 0.0

    def __call__(self, host: str, timeout: float) -> http.client.HTTPConnection:
        """The held connection to *host*, or a new one; its ``close`` is this object's."""
        if self._line is not None and (host != self._host or self._clock() - self._used > KEEP_S):
            self._drop()
        if self._line is None:
            self._line, self._host = self._connect(host, timeout), host
        return cast('http.client.HTTPConnection', self)

    def request(self, method: str, url: str, body: object = None, headers: Mapping[str, str] | None = None) -> None:
        """``HTTPConnection.request`` on the held connection."""
        self._answer = None
        if self._line is not None:
            self._line.request(method, url, body=cast('Any', body), headers=dict(headers or {}))

    def getresponse(self) -> http.client.HTTPResponse:
        """``HTTPConnection.getresponse`` of the held connection."""
        if self._line is None:
            raise http.client.NotConnected
        self._answer = self._line.getresponse()
        return self._answer

    def close(self) -> None:
        """Keep the connection when its answer was read whole and the server keeps it too; else close it."""
        if self._answer is not None and self._answer.isclosed() and not self._answer.will_close:
            self._used = self._clock()
        else:
            self._drop()

    def _drop(self) -> None:
        if self._line is not None:
            self._line.close()
        self._line = None


@dataclass(frozen=True)
class ServerTransport:
    """The server mailbox at *base* (``https://host/dev-lab``), authenticated by the forge *token*."""

    base: str
    token: str
    connect: Callable[[str, float], http.client.HTTPConnection] = forge_transport
    timeout: float = 15.0
    #: Seconds a ``since`` read long-polls the server for a first message (0: answer at once).
    wait: float = 0.0

    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None, *, query: str = '') -> dict[str, Any]:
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
        if not isinstance(found, dict):
            found = {}
        if answer.status != HTTPStatus.OK:
            said = str(cast('dict[str, Any]', found).get('error') or '')
            msg = f'{method} {target}: {answer.status} {said or payload[:200].decode("utf-8", "replace")}'
            raise MailRefused(msg)
        return cast('dict[str, Any]', found)

    def send(self, to: str, body: str, *, sender: str, harness: str, reply_to: str = '') -> str:
        """``POST /mail``; the message id."""
        row = {'to': to, 'body': body, 'sender': sender, 'harness': harness, 'reply_to': reply_to.lstrip('c')}
        return str(self.call('POST', 'mail', row)['id'])

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        """``GET /mail`` past ``cursor['after']``: whole messages, oldest first, and the cursor past them."""
        query = urllib.parse.urlencode({'to': to, 'after': int(cursor.get('after') or 0), 'wait': self.wait})
        found = self.call('GET', 'mail', query=query)
        return [_message(row) for row in found['messages']], {'after': int(found['cursor'])}

    def newest(self, names: Iterable[str], after: int) -> dict[str, int]:
        """``GET /mail?for=``: each of *names* with mail past *after* -> its newest id; long-polled :attr:`wait` s."""
        query = urllib.parse.urlencode({'for': ','.join(sorted(names)), 'after': after, 'wait': self.wait})
        return dict(self.call('GET', 'mail', query=query)['newest'])

    def presence(self) -> dict[str, Any]:
        """``GET /presence``: live sessions, addressees holding mail, recent senders' harnesses."""
        return dict(self.call('GET', 'presence'))

    def addressees(self) -> dict[str, str]:
        """Every addressee the server log holds mail for."""
        return dict(self.presence()['addressees'])

    def harnesses(self, _now: datetime) -> dict[str, str]:
        """Each recent sender -> the harness its last message declared (the server's window)."""
        return dict(self.presence()['harnesses'])

    def beat(self, session: str, *, seat: str, harness: str, machine: str, hears: str = '') -> None:
        """``POST /presence``: *session* is live here (*hears* ``server``: its hearer delivers this mailbox to it)."""
        row = {'session': session, 'seat': seat, 'harness': harness, 'machine': machine, 'hears': hears}
        self.call('POST', 'presence', row)

    def receipt(self, message_id: str, *, session: str, machine: str) -> bool:
        """``POST /receipts``: message *message_id* was delivered to *session* on *machine*; whether it was new."""
        return bool(self.call('POST', 'receipts', {'id': message_id, 'session': session, 'machine': machine})['new'])

    def receipts(self, message_id: str) -> list[dict[str, Any]]:
        """``GET /receipts``: every delivery of *message_id* (session, machine, hearer login, time)."""
        return list(self.call('GET', 'receipts', query=urllib.parse.urlencode({'id': message_id}))['receipts'])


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

    *gitea* is the Gitea inbox transport over the same *client* (``mailgitea.GiteaMailbox(client)``). The token
    presented is the one stored for the SERVER's host: from a checkout of another forge the client's own is that
    forge's secret, which the server refused and must never be sent (2026-12-27).
    """
    url = server_url() if server is None else server
    if not url:
        emit(NO_SERVER, err=True)
    if not url:
        return gitea
    host = urllib.parse.urlsplit(url).netloc
    own = client if client.forge.host == host else stored_client(replace(client.forge, host=host), cwd=Path.cwd())
    return FallbackTransport(ServerTransport(url, own.token), gitea)


def heartbeat(
    server: ServerTransport, seats: Mapping[str, set[str]], *, harness: str, machine: str, hears: str = ''
) -> list[str]:
    """Beat each session of *seats* (session -> the seats its tasks hold) as live; the sessions beaten.

    A session holding several seats beats once per seat, so ``mail who`` lists it under each.
    """
    beaten: list[str] = []
    for session, held in sorted(seats.items()):
        for seat in sorted(held) or ['']:
            server.beat(session, seat=seat, harness=harness, machine=machine, hears=hears)
        beaten.append(session)
    return beaten


def server_for(clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> ServerTransport | None:
    """The declared server mailbox as the hearer reads it; None when no host serves ``[ops.mail]``.

    The token presented is the forge client's for the repository on the server's own host (the Gitea the server
    checks tokens against).

    Raises:
        ValueError: a server is declared but no heard repository lives on its host (no token to present).

    """
    if not (url := server_url()):
        return None
    host = urllib.parse.urlsplit(url).netloc
    forge = next((f for f in forges if f.host == host), None)
    if forge is None:
        msg = f'[mail] server {url}: no repository under [repos] lives on {host} -- door: declare a checkout of one'
        raise ValueError(msg)
    return ServerTransport(url, clients(forge).token)


# the server mailbox client and its Gitea fallback: devlab-host messaging slice 2 (PROPOSED)
__provenance__ = ('original',)

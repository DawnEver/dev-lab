"""The server mailbox end to end: an in-process server on a local port, a fake Gitea, the real client door.

PLANTED CONTROLS: a call with no token and one Gitea refuses are each 401 naming the door, while the same call with
a token Gitea answers passes; a refusal never falls back to Gitea, only an unreachable server does.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, cast

import pytest

from dev_lab.dev import mail
from dev_lab.dev.mailserver import FallbackTransport, MailRefused, MailUnreachable, ServerTransport, heartbeat
from dev_lab.dev.mailtransport import Message
from dev_lab.ops import mailserve
from dev_lab.ops.mailstore import MailStore

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

TOKENS = {'tok-a': 'alice', 'tok-b': 'bob'}


class FakeGitea(BaseHTTPRequestHandler):
    asked: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        token = (self.headers.get('Authorization') or '').removeprefix('token ')
        FakeGitea.asked.append(token)
        login = TOKENS.get(token) if self.path == '/api/v1/user' else None
        data = json.dumps({'login': login} if login else {'message': 'token is required'}).encode()
        self.send_response(200 if login else 401)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base's signature
        return


def _up(server: ThreadingHTTPServer) -> str:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f'127.0.0.1:{server.server_address[1]}'


@pytest.fixture
def gitea() -> Iterator[str]:
    server = ThreadingHTTPServer(('127.0.0.1', 0), FakeGitea)
    FakeGitea.asked = []
    yield f'http://{_up(server)}'
    server.shutdown()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[MailStore]:
    found = MailStore(tmp_path / 'state' / 'mail.sqlite3')
    yield found
    found.close()


@pytest.fixture
def base(store: MailStore, gitea: str) -> Iterator[str]:
    server = mailserve.serve(store, mailserve.GiteaAuth(gitea), 0)
    yield f'http://{_up(server)}/dev-lab'
    server.shutdown()


def test_send_then_read_whole_messages_by_cursor(base: str) -> None:
    alice = ServerTransport(base, 'tok-a')
    first = alice.send('seat-a', 'line one\nline two', sender='seat-b', harness='claude')
    alice.send('seat-a', 'second', sender='seat-b', harness='codex', reply_to='c' + first)
    alice.send('other', 'not yours', sender='seat-b', harness='claude')
    got, cursor = ServerTransport(base, 'tok-b').since('seat-a', {})
    assert [m.body for m in got] == ['line one\nline two', 'second']
    assert (got[1].sender, got[1].harness, got[1].reply_to, got[1].to) == ('seat-b', 'codex', first, 'seat-a')
    assert ServerTransport(base, 'tok-b').since('seat-a', cursor) == ([], cursor)


def test_long_poll_wakes_on_send(base: str) -> None:
    reader = ServerTransport(base, 'tok-b', wait=10.0)
    threading.Timer(0.3, lambda: ServerTransport(base, 'tok-a').send('S', 'hi', sender='x', harness='h')).start()
    started = time.monotonic()
    got, _ = reader.since('S', {})
    assert [m.body for m in got] == ['hi']
    assert time.monotonic() - started < 5


@pytest.mark.parametrize('token', ['', 'tok-wrong'])
def test_unauthenticated_is_refused_naming_the_door(base: str, token: str) -> None:
    with pytest.raises(MailRefused, match=r'MAIL-UNAUTHENTICATED.*door'):
        ServerTransport(base, token).send('S', 'x', sender='x', harness='h')
    assert ServerTransport(base, 'tok-a').since('S', {})[0] == []  # control: nothing was appended


def test_token_answers_are_cached(gitea: str) -> None:
    auth = mailserve.GiteaAuth(gitea, ttl=60.0)
    assert [auth.login('token tok-a') for _ in range(3)] == ['alice'] * 3
    assert auth.login('token nope') is None
    assert auth.login('token nope') is None
    assert FakeGitea.asked == ['tok-a', 'nope']


def test_presence_and_who(base: str) -> None:
    server = ServerTransport(base, 'tok-a')
    beaten = heartbeat(server, {'s1': {'seat-a', 'seat-b'}, 's2': set()}, harness='claude', machine='m1')
    server.send('seat-a', 'x', sender='seat-b', harness='codex')
    said = server.presence()
    assert beaten == ['s1', 's2']
    assert sorted((p['session'], p['seat'], p['login']) for p in said['presence']) == [
        ('s1', 'seat-a', 'alice'), ('s1', 'seat-b', 'alice'), ('s2', '', 'alice')]  # fmt: skip
    assert server.addressees() == {'seat-a': 'server'}
    assert server.harnesses(datetime.now(UTC)) == {'seat-b': 'codex'}


def test_a_bad_request_is_refused_not_unreachable(base: str) -> None:
    with pytest.raises(MailRefused, match='needs'):
        ServerTransport(base, 'tok-a').send('', 'x', sender='x', harness='h')


class FakeGiteaBox:
    """A fallback transport holding messages in memory, Gitea's cursor shape."""

    def __init__(self) -> None:
        """No messages yet."""
        self.boxes: dict[str, list[Message]] = {}

    def send(self, to: str, body: str, *, sender: str, harness: str, reply_to: str = '') -> str:
        n = str(1000 + sum(len(b) for b in self.boxes.values()))
        self.boxes.setdefault(to, []).append(Message(n, sender, to, harness, '2026-12-10T00:00:00Z', body, reply_to))
        return n

    def since(self, to: str, cursor: Mapping[str, Any]) -> tuple[list[Message], dict[str, Any]]:
        seen = set(cursor.get('seen') or [])
        fresh = [m for m in self.boxes.get(to, []) if m.id not in seen]
        return fresh, {'seen': sorted(seen | {m.id for m in fresh})}

    def addressees(self) -> dict[str, str]:
        return dict.fromkeys(self.boxes, '#1')

    def harnesses(self, now: datetime) -> dict[str, str]:
        return {}


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def test_unreachable_server_falls_back_then_ingest_keeps_one_log(base: str, store: MailStore) -> None:
    gitea = FakeGiteaBox()
    down = FallbackTransport(ServerTransport(f'http://127.0.0.1:{_closed_port()}/dev-lab', 'tok-a'), gitea)
    sent = down.send('S', 'during the outage', sender='x', harness='h')
    assert [m.id for m in gitea.boxes['S']] == [sent]
    read, cursor = down.since('S', {})
    assert [m.body for m in read] == ['during the outage']
    assert mailserve.ingest(store, gitea) == 1
    assert mailserve.ingest(store, gitea) == 0  # marked ingested: never twice
    up = FallbackTransport(ServerTransport(base, 'tok-a'), gitea)
    up.send('S', 'after recovery', sender='x', harness='h')
    again, _ = up.since('S', cursor)
    assert [m.body for m in again] == ['after recovery']  # the ingested copy was already read on Gitea
    fresh, _ = up.since('S', {})
    assert [(m.body, m.origin) for m in fresh] == [('during the outage', f'gitea:{sent}'), ('after recovery', '')]


def test_a_refusal_never_falls_back(base: str) -> None:
    gitea = FakeGiteaBox()
    with pytest.raises(MailRefused):
        FallbackTransport(ServerTransport(base, 'bad'), gitea).send('S', 'x', sender='x', harness='h')
    assert gitea.boxes == {}


def test_unreachable_is_an_oserror() -> None:
    with pytest.raises(MailUnreachable):
        ServerTransport(f'http://127.0.0.1:{_closed_port()}/dev-lab', 't').presence()


class _Client:
    """The two facts the CLI reads of a forge client before any Gitea call: its token and repository identity."""

    token = 'tok-a'  # noqa: S105 -- a fake

    forge = SimpleNamespace(identity='forge.example/o/r')


def test_the_cli_sends_through_the_server_and_who_reads_presence(base: str, capsys: pytest.CaptureFixture[str]) -> None:
    env = {'LAB_SEAT': 'seat-b'}
    assert (
        mail.main(
            ['send', 'S', '--body-file', '-'],
            client=cast('Client', _Client()),
            env=env,
            stdin='via server',
            server=base,
        )
        == 0
    )
    heartbeat(ServerTransport(base, 'tok-a'), {'s1': {'S'}}, harness='claude', machine='m1')
    assert mail.main(['who', '--json'], client=cast('Client', _Client()), env=env, server=base) == 0
    said = json.loads(capsys.readouterr().out.split('\n', 1)[1])
    assert [(p['session'], p['seat']) for p in said['presence']] == [('s1', 'S')]
    assert [m.body for m in ServerTransport(base, 'tok-b').since('S', {})[0]] == ['via server']


def test_the_mailbox_url_is_derived_from_the_one_host_serving_it(tmp_path: Path) -> None:
    from dev_lab.dev.mailserver import served_at  # noqa: PLC0415 -- the derivation under test

    hosts = tmp_path / 'hosts'
    hosts.mkdir()
    (hosts / 'ws.toml').write_text('[dev]\nmachine = "ws"\n', encoding='utf-8')
    assert served_at(hosts) == ''  # no host serves it: the Gitea transport alone
    (hosts / 'forge.toml').write_text('[ops.mail]\nport = 8793\nsite = "forge.example"\n', encoding='utf-8')
    assert served_at(hosts) == 'https://forge.example/dev-lab'
    (hosts / 'other.toml').write_text('[ops.mail]\nport = 1\nsite = "other.example"\n', encoding='utf-8')
    with pytest.raises(ValueError, match='one host serves the mailbox'):
        served_at(hosts)

"""The server mailbox end to end: an in-process server on a local port, a fake Gitea, the real client door.

PLANTED CONTROLS: a call with no token and one Gitea refuses are each 401 naming the door, while the same call with
a token Gitea answers passes; a refusal never falls back to Gitea, only an unreachable server does.
"""

from __future__ import annotations

import json
import socket
import sqlite3
import threading
import time
import urllib.parse
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, cast

import pytest

from dev_lab.dev import _forgefeed_hear, _forgefeed_inbox, _forgefeed_mail, mail
from dev_lab.dev.mailserver import (
    FallbackTransport,
    KeptLine,
    MailRefused,
    MailUnreachable,
    ServerTransport,
    heartbeat,
    served_at,
)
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


def test_a_refused_letter_is_read_whole_so_its_sender_reads_the_refusal(base: str) -> None:
    """2026-12-30 (Windows): closed on the unread letter, the connection was reset and the server "unreachable"."""
    for _ in range(5):
        with pytest.raises(MailRefused, match='MAIL-UNAUTHENTICATED'):
            ServerTransport(base, 'tok-wrong').send('S', 'x' * 200_000, sender='x', harness='h')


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
    """What the CLI reads of a forge client before any Gitea call: its token, and a repository on *base*'s host."""

    token = 'tok-a'  # noqa: S105 -- a fake

    def __init__(self, base: str) -> None:
        self.forge = SimpleNamespace(identity='forge.example/o/r', host=urllib.parse.urlsplit(base).netloc)


def test_the_cli_sends_through_the_server_and_who_reads_presence(base: str, capsys: pytest.CaptureFixture[str]) -> None:
    env = {'LAB_SEAT': 'seat-b'}
    assert (
        mail.main(
            ['send', 'S', '--body-file', '-'],
            client=cast('Client', _Client(base)),
            env=env,
            stdin='via server',
            server=base,
        )
        == 0
    )
    heartbeat(ServerTransport(base, 'tok-a'), {'s1': {'S'}}, harness='claude', machine='m1')
    assert mail.main(['who', '--json'], client=cast('Client', _Client(base)), env=env, server=base) == 0
    said = json.loads(capsys.readouterr().out.split('\n', 1)[1])
    assert [(p['session'], p['seat']) for p in said['presence']] == [('s1', 'S')]
    assert [m.body for m in ServerTransport(base, 'tok-b').since('S', {})[0]] == ['via server']


def test_the_mailbox_url_is_derived_from_the_one_host_serving_it(tmp_path: Path) -> None:

    hosts = tmp_path / 'hosts'
    hosts.mkdir()
    (hosts / 'ws.toml').write_text('[dev]\nmachine = "ws"\n', encoding='utf-8')
    assert served_at(hosts) == ''  # no host serves it: the Gitea transport alone
    (hosts / 'forge.toml').write_text('[ops.mail]\nport = 8793\nsite = "forge.example"\n', encoding='utf-8')
    assert served_at(hosts) == 'https://forge.example/dev-lab'
    (hosts / 'other.toml').write_text('[ops.mail]\nport = 1\nsite = "other.example"\n', encoding='utf-8')
    with pytest.raises(ValueError, match='one host serves the mailbox'):
        served_at(hosts)


def test_receipts_are_one_row_per_message_and_session(base: str) -> None:
    server = ServerTransport(base, 'tok-a')
    sent = server.send('S', 'x', sender='y', harness='h')
    assert server.receipts(sent) == []
    assert server.receipt(sent, session='s1', machine='m1') is True
    assert server.receipt(sent, session='s1', machine='m1') is False, 'PLANTED CONTROL: a receipt is recorded once'
    assert [(r['session'], r['machine'], r['login']) for r in server.receipts(sent)] == [('s1', 'm1', 'alice')]
    other = server.send('S', 'z', sender='y', harness='h')
    assert server.receipts(other) == [], "PLANTED CONTROL: one message's receipts are not another's"
    with pytest.raises(MailRefused, match='needs'):
        server.receipt('', session='s1', machine='m1')


def test_a_log_made_before_receipts_opens_and_beats(tmp_path: Path) -> None:

    path = tmp_path / 'old.sqlite3'
    with sqlite3.connect(path) as old:
        old.execute(
            'CREATE TABLE presence (session TEXT NOT NULL, seat TEXT NOT NULL, harness TEXT NOT NULL, '
            'machine TEXT NOT NULL, login TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (session, seat))'
        )
    old.close()
    store = MailStore(path)
    store.beat({'session': 's1', 'hears': 'server'}, login='a')
    assert [p['hears'] for p in store.present(0)] == ['server']
    store.close()


def test_the_server_ends_itself_once_an_upgrade_installed_other_code(tmp_path: Path) -> None:
    """Measured 2026-12-24: forge-a1 ran the mailbox of an older commit for days, no upgrade restarts this unit."""
    store = MailStore(tmp_path / 'mail.sqlite')
    server = mailserve.serve(store, mailserve.GiteaAuth('http://127.0.0.1:9', 60.0), 0)
    serving = threading.Thread(target=server.serve_forever)
    serving.start()
    seen = iter(['old', 'old', 'uninstalled', 'old', 'new'])
    mailserve.until_upgraded(server, every=0.0, installed=lambda: next(seen))
    serving.join(timeout=10)
    server.server_close()
    store.close()
    assert not serving.is_alive()
    assert next(seen, None) is None, 'PLANTED CONTROL: the same commit, or none for a moment, ends nothing'


def _held() -> dict[str, set[str]]:
    return {'s1': {'S'}, 's2': {'T'}}


def test_the_hearer_delivers_server_mail_unasked_once_and_receipts_it(base: str) -> None:
    sender = ServerTransport(base, 'tok-b')
    to_s = sender.send('S', 'for S\nsecond line', sender='seat-x', harness='codex')
    sender.send('U', 'for a seat no session here holds', sender='seat-x', harness='codex')
    to_s1 = sender.send('s1', 'to the session id', sender='seat-x', harness='codex')
    hearer = ServerTransport(base, 'tok-a')
    done = _forgefeed_hear.hear_server(hearer, _held(), machine='m1')
    assert sorted(done) == [('s1', to_s), ('s1', to_s1)]
    got = _forgefeed_inbox.take_unread('s1')
    assert len(got) == 2
    assert 'second line' in got[0], 'WHOLE, with no manual `mail inbox`'
    assert _forgefeed_inbox.take_unread('s2') == [], "PLANTED CONTROL: another seat's mail reaches no other session"
    assert [(r['session'], r['machine']) for r in sender.receipts(to_s)] == [('s1', 'm1')]
    assert _forgefeed_hear.hear_server(hearer, _held(), machine='m1') == []
    assert _forgefeed_inbox.take_unread('s1') == [], 'PLANTED CONTROL: a message reaches a session once'


def test_one_held_request_is_the_bell_of_every_addressee(base: str) -> None:
    sender = ServerTransport(base, 'tok-b')
    first = int(sender.send('S', 'one', sender='x', harness='h'))
    sender.send('U', "PLANTED CONTROL: nobody's here", sender='x', harness='h')
    bell = ServerTransport(base, 'tok-a', wait=10.0)
    assert bell.newest(['S', 's1', 'T'], 0) == {'S': first}
    threading.Timer(0.3, lambda: sender.send('T', 'two', sender='x', harness='h')).start()
    started = time.monotonic()
    assert list(bell.newest(['S', 's1', 'T'], first)) == ['T']
    assert time.monotonic() - started < 5
    assert ServerTransport(base, 'tok-a').newest(['S', 's1'], first) == {}


def test_mail_is_delivered_when_it_is_sent_not_at_the_next_pass(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Toolchain D298: a message waited up to a minute for the next pass."""
    monkeypatch.setattr(_forgefeed_mail, '_server', lambda *_: ServerTransport(base, 'tok-a'))
    monkeypatch.setattr(_forgefeed_mail, '_held', _held)
    with _forgefeed_mail.beside(cast('Any', None), list, on=True, every_s=600.0):
        time.sleep(0.5)
        ServerTransport(base, 'tok-b').send('S', 'at once', sender='x', harness='h')
        deadline, got = time.monotonic() + 5, []
        while not got and time.monotonic() < deadline:
            got = _forgefeed_inbox.take_unread('s1')
            time.sleep(0.02)
        ServerTransport(base, 'tok-b').send('S', 'lets the held request end', sender='x', harness='h')
    assert len(got) == 1
    assert 'at once' in got[0]


class _KeepingServer(BaseHTTPRequestHandler):
    """A front that keeps connections, as the family's does; counts the connections it accepted."""

    protocol_version = 'HTTP/1.1'
    made: ClassVar[list[object]] = []

    def setup(self) -> None:
        super().setup()
        _KeepingServer.made.append(self.client_address)

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers['Content-Length']))
        data = b'{"id": 5}'
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_: object) -> None:
        return


def test_a_kept_connection_serves_the_next_message_and_an_idle_one_is_made_anew() -> None:
    server = ThreadingHTTPServer(('127.0.0.1', 0), _KeepingServer)
    server.daemon_threads = True
    _KeepingServer.made = []
    url, now = f'http://{_up(server)}/dev-lab', [0.0]
    kept = ServerTransport(url, 't', connect=KeptLine(clock=lambda: now[0]))
    for _ in range(3):
        assert kept.send('S', 'x', sender='a', harness='h') == '5'
    assert len(_KeepingServer.made) == 1
    now[0] = 61.0
    kept.send('S', 'x', sender='a', harness='h')
    assert len(_KeepingServer.made) == 2
    plain = ServerTransport(url, 't')
    for _ in range(2):
        plain.send('S', 'x', sender='a', harness='h')
    assert len(_KeepingServer.made) == 4, 'PLANTED CONTROL: an ordinary transport connects for each'
    server.shutdown()


def test_a_kept_connection_that_failed_is_not_used_again(base: str) -> None:
    kept = ServerTransport(base, 'tok-a', connect=KeptLine())
    with pytest.raises(MailRefused):
        kept.call('GET', 'mail')
    assert kept.send('S', 'after a refusal', sender='a', harness='h')
    dead = ServerTransport('http://127.0.0.1:9/dev-lab', 't', connect=KeptLine())
    for _ in range(2):
        with pytest.raises(MailUnreachable):
            dead.send('S', 'x', sender='a', harness='h')


def test_a_refused_receipt_holds_no_mail_back(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured 2026-12-24: an older server refused every receipt, so each tick delivered one message and stopped."""
    sender = ServerTransport(base, 'tok-b')
    for body in ('first', 'second'):
        sender.send('S', body, sender='x', harness='h')
    sender.send('T', 'third', sender='x', harness='h')

    def refuse(*_a: object, **_k: object) -> bool:
        msg = 'POST /dev-lab/receipts: 405'
        raise MailRefused(msg)

    monkeypatch.setattr(ServerTransport, 'receipt', refuse)
    with pytest.raises(MailRefused, match='405'):
        _forgefeed_hear.hear_server(ServerTransport(base, 'tok-a'), _held(), machine='m1')
    assert [len(_forgefeed_inbox.take_unread(s)) for s in ('s1', 's2')] == [2, 1]
    assert _forgefeed_hear.hear_server(ServerTransport(base, 'tok-a'), _held(), machine='m1') == []


def test_first_sight_skips_mail_older_than_its_window(base: str) -> None:
    ServerTransport(base, 'tok-b').send('S', 'old news', sender='x', harness='h')
    later = time.time() + 2 * _forgefeed_hear.FIRST_SIGHT_S
    hearer = ServerTransport(base, 'tok-a')
    assert _forgefeed_hear.hear_server(hearer, _held(), machine='m1', now=later) == []
    fresh = ServerTransport(base, 'tok-b').send('S', 'new', sender='x', harness='h')
    assert _forgefeed_hear.hear_server(hearer, _held(), machine='m1', now=later) == [('s1', fresh)]


def test_a_ping_is_answered_by_the_hearer_and_never_shown_to_the_agent(
    base: str, capsys: pytest.CaptureFixture[str]
) -> None:
    hearer = ServerTransport(base, 'tok-a')
    threading.Timer(0.5, lambda: _forgefeed_hear.hear_server(hearer, _held(), machine='m1')).start()
    code = mail.main(['ping', 'S', '--timeout', '3', '--from', 'pinger'], client=cast('Client', _Client(base)), env={},
                     server=base)  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0, out
    assert 'pong from s1 on m1' in out
    assert _forgefeed_inbox.take_unread('s1') == [], 'the ping never reaches the agent'
    assert _forgefeed_hear.hear_server(hearer, {'s9': {'pinger'}}, machine='m1') == [], 'nor does the pong'


def test_a_ping_no_hearer_answers_says_why(base: str, capsys: pytest.CaptureFixture[str]) -> None:
    code = mail.main(['ping', 'NOBODY', '--timeout', '0.5', '--from', 'pinger'], client=cast('Client', _Client(base)),
                     env={}, server=base)  # fmt: skip
    assert code == 1
    assert 'no pong' in capsys.readouterr().err


def test_status_lists_the_receipts_of_a_message(base: str, capsys: pytest.CaptureFixture[str]) -> None:
    sent = ServerTransport(base, 'tok-b').send('S', 'x', sender='y', harness='h')
    client = cast('Client', _Client(base))
    assert mail.main(['status', f'c{sent}'], client=client, env={}, server=base) == 1, 'PLANTED CONTROL: none yet'
    _forgefeed_hear.hear_server(ServerTransport(base, 'tok-a'), _held(), machine='m1')
    assert mail.main(['status', f'c{sent}'], client=client, env={}, server=base) == 0
    assert f'c{sent} delivered to s1 on m1' in capsys.readouterr().out


def test_who_marks_whether_a_hearer_covers_each_session(base: str, capsys: pytest.CaptureFixture[str]) -> None:
    server = ServerTransport(base, 'tok-a')
    heartbeat(server, {'s1': {'S'}}, harness='claude', machine='m1', hears='server')
    heartbeat(server, {'s2': {'T'}}, harness='codex', machine='m2')
    assert mail.main(['who'], client=cast('Client', _Client(base)), env={}, server=base) == 0
    lines = {line.split()[1]: line for line in capsys.readouterr().out.splitlines() if line.strip()}
    assert lines['s1'].endswith(' hears')
    assert 'NOT HEARD' in lines['s2'], 'PLANTED CONTROL: a session no hearer covers says so'

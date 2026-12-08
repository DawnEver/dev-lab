"""devlab-host stage 2: the host's one forge reader serves each session's events; ``await`` subscribes there.

Each test runs the child's REAL loopback endpoint (or a planted stand-in for the host) and plants the case its check
must say no to: no host, a refused token, a restarting child.
"""

from __future__ import annotations

import json
import socket
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.dev import _forgefeed_inbox, devlabhost, forgefeedhost, hookserve, sessionfeed, sessionwake

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_TOKEN = 'k' * 43


@pytest.fixture
def child(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """The forge child's endpoint (no hearer thread) on a free port; the token every ask carries."""
    monkeypatch.setattr(hookserve, 'token', lambda _home=None: _TOKEN)
    server = ThreadingHTTPServer(('127.0.0.1', 0), forgefeedhost._handler(_TOKEN))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def test_an_event_already_held_is_answered_at_once_and_consumed(child: int) -> None:
    _forgefeed_inbox.deliver('s1', 'forge#4 (pr) changed: review asked')
    assert forgefeedhost.ask('s1', 5, port=child) == ['forge#4 (pr) changed: review asked']
    assert forgefeedhost.ask('s1', 0, port=child) == [], 'consumed: never said twice'


def test_a_held_long_poll_answers_the_moment_the_event_lands(child: int) -> None:
    threading.Timer(0.6, lambda: _forgefeed_inbox.deliver('s2', 'forge#5 changed')).start()
    assert forgefeedhost.ask('s2', 20, port=child) == ['forge#5 changed']


def test_one_event_reaches_every_subscriber_of_its_task(child: int) -> None:
    for session in ('a1', 'a2', 'a3'):
        assert forgefeedhost.ask(session, 0, task='lane', port=child) == []
        assert sessionfeed.subscriptions(session).tasks == {'lane'}, 'subscribed by task through the endpoint'
    for session in sessionfeed.listeners('forge#9', {'lane'}):  # what the hearer's delivery does
        _forgefeed_inbox.deliver(session, 'forge#9 changed')
    assert [forgefeedhost.ask(s, 5, port=child) for s in ('a1', 'a2', 'a3')] == [['forge#9 changed']] * 3


def test_no_host_is_today_s_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hookserve, 'token', lambda _home=None: _TOKEN)
    assert forgefeedhost.ask('s3', 5, port=_free_port()) is None


def test_a_refused_token_or_an_unknown_route_is_today_s_path(child: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hookserve, 'token', lambda _home=None: 'x' * 43)
    assert forgefeedhost.ask('s4', 1, port=child) is None
    monkeypatch.setattr(hookserve, 'token', lambda _home=None: _TOKEN)
    assert forgefeedhost.ask('s4', 0, port=child) == [], 'PLANTED CONTROL: the right token is served'


def test_a_restarting_child_is_retried_within_the_wait_never_today_s_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hookserve, 'token', lambda _home=None: _TOKEN)
    asked: list[str] = []

    class Restarting(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's name
            pass

        def do_GET(self) -> None:
            asked.append(self.path)
            status, body = (HTTPStatus.SERVICE_UNAVAILABLE, {}) if len(asked) < 3 else (HTTPStatus.OK, {'lines': ['x']})
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    host = ThreadingHTTPServer(('127.0.0.1', 0), Restarting)
    threading.Thread(target=host.serve_forever, daemon=True).start()
    try:
        assert forgefeedhost.ask('s5', 10, port=host.server_address[1]) == ['x']
    finally:
        host.shutdown()
    assert len(asked) == 3


def test_a_session_that_is_no_native_id_is_refused_by_name(child: int) -> None:
    request = f'GET /forge/events?session=a%20b&wait=0 HTTP/1.0\r\nAuthorization: Bearer {_TOKEN}\r\n\r\n'
    with socket.create_connection(('127.0.0.1', child)) as stream:
        stream.sendall(request.encode())
        said = stream.makefile('rb').read().decode()
    assert ' 400 ' in said.splitlines()[0]
    assert 'session=<native id>' in said


def test_await_asks_the_host_first_and_reads_its_inbox_only_when_no_host_serves(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _forgefeed_inbox.deliver('s6', 'forge#6 changed (the inbox)')
    assert sessionwake.cli(['--session', 's6', '--timeout', '1 s'], host=lambda _s, _w: ['forge#6 (the host)']) == 0
    said = capsys.readouterr().out
    assert 'forge#6 (the host)' in said
    assert 'the inbox' not in said
    assert sessionwake.cli(['--session', 's6', '--timeout', '1 s'], host=lambda _s, _w: None) == 0
    assert 'forge#6 changed (the inbox)' in capsys.readouterr().out, "no host: today's path"


def test_follow_streams_each_host_round_and_falls_back_per_round(capsys: pytest.CaptureFixture[str]) -> None:
    rounds = iter([['h1', 'h2'], [], None])
    _forgefeed_inbox.deliver('s8', 'inbox line')

    def host(_session: str, _wait: float) -> list[str] | None:
        try:
            return next(rounds)
        except StopIteration:
            raise KeyboardInterrupt from None

    def sleep(_s: float) -> None:
        return

    with pytest.raises(KeyboardInterrupt):
        sessionwake.follow('s8', sleep=sleep, host=host)
    assert capsys.readouterr().out.splitlines() == ['h1', 'h2', 'inbox line']


def test_the_forge_child_is_declared_only_when_opted_in(tmp_path: Path) -> None:
    root = tmp_path / 'repo'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "output/logs"\n', encoding='utf-8')
    plain = devlabhost.declaration(root, 'py', tmp_path / 'home')
    assert [c['name'] for c in cast('list[dict[str, object]]', plain['children'])] == ['hookserve']
    assert plain['forge'] is None
    opted = devlabhost.declaration(root, 'py', tmp_path / 'home', forge=True)
    assert cast('list[dict[str, object]]', opted['children'])[1] == {
        'name': 'forge',
        'argv': ['py', '-m', 'dev_lab.dev.forgefeedhost', 'serve', '--port', str(forgefeedhost.FORGE_PORT)],
        'cwd': str(root),
    }
    assert opted['forge'] == {'port': forgefeedhost.FORGE_PORT, 'wait_max_ms': int(forgefeedhost.WAIT_MAX_S * 1000)}

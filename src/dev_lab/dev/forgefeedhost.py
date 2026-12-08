"""THE HOST'S FORGE READER (PROPOSED, devlab-host stage 2; docs-src/dev/devlab-host.md): one reader, many subscribers.

``devlab-host`` supervises this module's ``serve`` as its ``forge`` child when started with ``--forge`` (opt-in). The
child does two things in one process:

* IT IS THE MACHINE HEARER. A thread runs :func:`dev_lab.dev.forgefeed.run` -- the same tick, one feed read per
  declared repository through the shared read cache, rate budget and call log (:mod:`dev_lab.dev.forgehttpcache`).
  The host, not a session, owns its interpreter, so it yields only to a superseded venv, never to "not the declared
  tool environment" (the rule for a hearer a session detached). While another hearer holds the machine lock, the
  thread retries every tick instead of hearing twice.
* IT SERVES THE EVENTS. ``GET /forge/events?session=<id>[&task=<slug>]&wait=<s>`` long-polls the session's inbox: it
  subscribes the session to *task* when named, answers the moment the inbox holds an event, and resolves each changed
  thread's unread comments HERE, the one process that reads the forge -- ``{"lines": [...]}``; ``[]`` at *wait*.

The host relays ``/forge/...`` to this child behind the per-user token (:func:`dev_lab.dev.hookserve.token`), and
``forgefeed await`` asks the host first (:func:`ask`): a host that is down, or up without the forge child, answers
``None`` and the await takes today's path (its own inbox poll). During the opt-in trial that is a dual path; its
removal is the next step after the user sees the live result.

``python -m dev_lab.dev.forgefeedhost serve [--port <n>]``.
"""

from __future__ import annotations

import contextlib
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['FORGE_PORT', 'WAIT_MAX_S', 'ask', 'main', 'serve']

#: The forge child's loopback port, beside the hook service (47613) and the host (47614).
FORGE_PORT: Final = 47615
#: The longest one long-poll holds: the host's relay waits this plus a margin.
WAIT_MAX_S: Final = 300.0
#: How often a held long-poll looks at its inbox (a local file read; no forge call).
_LOOK_S: Final = 0.5
#: How long a refused hearer (another holds the machine lock) waits before it tries again.
_RETRY_S: Final = 30.0
_LOOPBACK: Final = '127.0.0.1'


def _hear(stopped: threading.Event) -> None:
    """Be the machine hearer until *stopped*: :func:`forgefeed.run`, retried while another hearer holds the lock."""
    from dev_lab.dev import forgefeed  # noqa: PLC0415 -- the hearer's imports are the child's, not the client's
    from dev_lab.dev.forgefeedstatus import env_superseded  # noqa: PLC0415
    from dev_lab.dev.forgewatch import clients_at  # noqa: PLC0415

    while not stopped.is_set():
        code = forgefeed.run(clients=clients_at(Path.cwd()), yielding=env_superseded)
        if code == forgefeed.YIELDED:
            stopped.set()  # a superseded venv: the child exits and the host restarts it
            return
        emit(f'forgefeedhost: another hearer holds the machine lock; retry in {_RETRY_S:.0f} s', err=True)
        stopped.wait(_RETRY_S)


def events(
    session: str, task: str, wait_s: float, *, look_s: float = _LOOK_S, clock: Callable[[], float] = time.monotonic
) -> list[str]:
    """*session*'s events within *wait_s*, each with its thread's unread comments; *task* subscribed first."""
    from dev_lab.dev import _forgefeed_inbox, _forgefeed_session, sessionfeed, sessionwake  # noqa: PLC0415

    if task:
        sessionfeed.subscribe(session, tasks=(task,))
    deadline = clock() + wait_s
    while not (found := _forgefeed_inbox.take_events(session)):
        if clock() >= deadline:
            return []
        time.sleep(look_s)
    return sessionwake.said(session, found, _forgefeed_session.unread)


def _handler(secret: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's name
            pass

        def _answer(self, status: HTTPStatus, body: object) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            from dev_lab.dev import native_session  # noqa: PLC0415

            if self.headers.get('Authorization', '') != f'Bearer {secret}':
                self._answer(HTTPStatus.UNAUTHORIZED, {'error': 'no or stale bearer token'})
                return
            url = urllib.parse.urlsplit(self.path)
            if url.path != '/forge/events':
                self._answer(HTTPStatus.NOT_FOUND, {'error': f'no route {url.path}; ask /forge/events'})
                return
            query = urllib.parse.parse_qs(url.query)
            session, task = query.get('session', [''])[0], query.get('task', [''])[0]
            try:
                wait_s = min(max(float(query.get('wait', ['0'])[0]), 0.0), WAIT_MAX_S)
            except ValueError:
                wait_s = -1.0
            if not native_session.valid(session) or wait_s < 0:
                self._answer(HTTPStatus.BAD_REQUEST, {'error': 'name session=<native id> and wait=<seconds>'})
                return
            self._answer(HTTPStatus.OK, {'lines': events(session, task, wait_s)})

    return Handler


def serve(port: int = FORGE_PORT) -> int:
    """Hear the forge and serve its events on loopback *port* until the hearer yields; 2 when the port is held."""
    from dev_lab.dev.hookserve import token  # noqa: PLC0415

    try:
        server = ThreadingHTTPServer((_LOOPBACK, port), _handler(token()))
    except OSError as held:
        emit(f'forgefeedhost: cannot listen on {_LOOPBACK}:{port} ({held}); door: devlab-host status', err=True)
        return 2
    server.daemon_threads = True
    stopped = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    emit(f'forgefeedhost: serving forge events on {_LOOPBACK}:{port}', err=True)
    _hear(stopped)
    server.shutdown()
    return 0


#: The host's answer while its forge child restarts: retried within the caller's wait.
_RESTARTING: Final = HTTPStatus.SERVICE_UNAVAILABLE


def ask(
    session: str, wait_s: float, *, task: str = '', port: int | None = None, clock: Callable[[], float] = time.monotonic
) -> list[str] | None:
    """*session*'s events through the host within *wait_s*; ``None`` when no host serves the forge (today's path).

    While the host answers that its forge child is restarting (503), the ask retries every second within *wait_s*:
    a restart is the host's to heal, never a reason to read the forge from a session.
    """
    from dev_lab.dev.agent_wiring import HOST_PORT  # noqa: PLC0415
    from dev_lab.dev.hookserve import token  # noqa: PLC0415

    deadline = clock() + wait_s
    secret = token()
    while True:
        left = max(deadline - clock(), 0.0)
        hold = min(left, WAIT_MAX_S)
        query = urllib.parse.urlencode({'session': session, 'wait': f'{hold:.0f}'} | ({'task': task} if task else {}))
        request = urllib.request.Request(
            f'http://{_LOOPBACK}:{HOST_PORT if port is None else port}/forge/events?{query}',
            headers={'Authorization': f'Bearer {secret}'},
        )
        try:
            with urllib.request.urlopen(request, timeout=hold + 15) as got:  # noqa: S310
                lines = json.loads(got.read()).get('lines')
                if lines or left <= hold:
                    return [str(line) for line in lines or []]
                continue
        except urllib.error.HTTPError as answered:
            if answered.code != _RESTARTING:
                return None  # up without the forge child (404) or refusing (401): today's path
        except OSError, ValueError:
            return None  # nothing answers: today's path
        if clock() >= deadline:
            return []
        time.sleep(1.0)


def main(argv: list[str] | None = None) -> int:
    """``serve [--port <n>]``."""
    args = list(sys.argv[1:] if argv is None else argv)
    match args:
        case ['serve']:
            return serve()
        case ['serve', '--port', port] if port.isdigit():
            return serve(int(port))
        case _:
            emit('usage: python -m dev_lab.dev.forgefeedhost serve [--port <n>]', err=True)
            return 2


if __name__ == '__main__':
    with contextlib.suppress(KeyboardInterrupt):
        raise SystemExit(main())


# ORIGINAL: devlab-host stage 2, the one forge reader serving every session's events (PROPOSED)
__provenance__ = ('original',)

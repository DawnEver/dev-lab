"""THE SERVER MAILBOX (PROPOSED, toolchain 2026-12-10, D190/D192): addressed mail and presence, served on forge-a1.

``python -m dev_lab.ops.mailserve --port P --state DIR --gitea URL`` is the ``dev-lab-ops-mail`` unit
(:func:`dev_lab.ops.install.files` renders it from ``[ops.mail]``, :class:`Mail`), on ``127.0.0.1:P`` only; Caddy
routes the allowlisted site's :data:`PATHS` to it beside the consent HTTPS door. The log is
:class:`~dev_lab.ops.mailstore.MailStore` under ``state`` -- the single source of truth.

* ``POST /dev-lab/mail`` ``{to, body, sender, harness, reply_to}`` -> ``{id}``.
* ``GET /dev-lab/mail?to=<addr>&after=<id>&wait=<s>`` -> ``{messages, cursor}``: whole messages past the cursor,
  long-polled up to ``wait`` (capped at :data:`WAIT_MAX_S`).
* ``GET /dev-lab/mail?for=<addr>,<addr>...&after=<id>&wait=<s>`` -> ``{newest}``: which of these addressees have mail
  past the id, each with its newest: ONE held request is the bell of a whole machine (PROPOSED).
* ``POST /dev-lab/presence`` ``{session, seat, harness, machine, hears}`` -> ``{ok}``: one session's heartbeat
  (``hears = server``: its machine's hearer delivers this mailbox to it unasked).
* ``GET /dev-lab/presence`` -> ``{presence, addressees, harnesses}``: who is live (:data:`PRESENT_S`), who has mail,
  each recent sender's harness -- what ``mail who`` prints.
* ``POST /dev-lab/receipts`` ``{id, session, machine}`` -> ``{new}``: a hearer delivered message ``id`` to ``session``.
* ``GET /dev-lab/receipts?id=<id>`` -> ``{receipts}``: every delivery of one message -- what ``mail status`` prints.

AUTH IS THE FORGE TOKEN THE SESSIONS ALREADY HOLD: ``Authorization: token <t>`` is validated against Gitea's
``GET /api/v1/user`` (:class:`GiteaAuth`, answers cached :attr:`Mail.auth_ttl`); no second identity system. A call
without one is refused 401 naming the door.

RECOVERY: with ``fallback_repo`` declared, every ``ingest_every`` the server reads the Gitea fallback inboxes
(slice 1's ``GiteaMailbox``) past its stored cursor and appends each message once (``origin = gitea:<id>``,
:func:`ingest`), so ONE log stays the truth after an outage.

IT RUNS THE INSTALLED CODE: an upgrade moves the package, not this process, so the server ends itself when the
installed commit is no longer the one it started on (:func:`until_upgraded`) and its unit starts it again. Measured
2026-12-24: main had carried the receipts for a day, and forge-a1 still answered them 405.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import threading
import time
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev.forge import forge_of_url, forge_transport
from dev_lab.dev.mailtransport import PREFIX
from dev_lab.dev.tablequantity import quantity
from dev_lab.ops.mailstore import DB_NAME, MailStore
from dev_lab.supervise.card import installed_sha

if TYPE_CHECKING:
    from dev_lab.dev.mailtransport import MailTransport

__all__ = ['PATHS', 'GiteaAuth', 'Mail', 'handler', 'ingest', 'main', 'serve', 'until_upgraded']

#: The URL paths the server answers, inside the allowlisted Caddy site.
PATHS: Final = (f'{PREFIX}/mail', f'{PREFIX}/presence', f'{PREFIX}/receipts')
#: How often the running server looks whether an upgrade installed other code, in seconds.
UPGRADE_LOOK_S: Final = 30.0
#: The longest a ``GET /mail`` holds its answer open waiting for a first message.
WAIT_MAX_S: Final = 55.0
#: How recent a heartbeat must be for ``GET /presence`` to list its session.
PRESENT_S: Final = 600.0
#: How far back ``GET /presence`` reads each sender's last declared harness.
HARNESS_S: Final = 72 * 3600.0
#: The largest request body read.
BODY_MAX: Final = 256 * 1024
#: The refusal of a call presenting no valid forge token, with its door.
UNAUTHENTICATED: Final = (
    'MAIL-UNAUTHENTICATED: present the forge token your forge client holds (Authorization: token <t>); '
    'door: `python -m dev_lab.dev.forgecli whoami` shows whether this machine holds one'
)


@dataclass(frozen=True)
class Mail:
    """``[ops.mail]``: the server mailbox's port, state directory, Gitea (token check) and optional fallback ingest.

    ``site`` is the allowlisted Caddy site its :data:`PATHS` are routed in (empty: not routed); ``user`` the
    account the unit runs as (owner of ``state``). ``fallback_repo`` is the clone URL whose ``seat-inbox`` issues are
    the Gitea fallback, read with the token in ``fallback_token_file`` (root/user 600); empty: no ingest.
    """

    port: int
    state: str = '/var/lib/dev-lab-ops/mail'
    gitea: str = 'http://127.0.0.1:3000'
    site: str = ''
    user: str = 'dev-lab-mail'
    auth_ttl: float = quantity('duration', 60.0)
    fallback_repo: str = ''
    fallback_token_file: str = ''
    ingest_every: float = quantity('duration', 60.0)


def _gitea_user(base: str, token: str) -> str | None:
    """The login Gitea at *base* answers for *token*, or None when it refuses it."""
    parts = urllib.parse.urlsplit(base)
    conn = forge_transport(parts.netloc, 10.0)
    try:
        conn.request('GET', parts.path.rstrip('/') + '/api/v1/user', headers={'Authorization': f'token {token}'})
        answer = conn.getresponse()
        payload = answer.read()
    finally:
        conn.close()
    if answer.status != HTTPStatus.OK:
        return None
    login = json.loads(payload or b'{}').get('login')
    return str(login) if login else None


@dataclass
class GiteaAuth:
    """Token -> forge login, asked of Gitea and cached *ttl* seconds (a refusal too, so a bad token is not a flood)."""

    base: str
    ttl: float = 60.0
    ask: Callable[[str, str], str | None] = _gitea_user
    clock: Callable[[], float] = time.monotonic
    _seen: dict[str, tuple[float, str | None]] = field(default_factory=dict[str, tuple[float, str | None]])

    def login(self, header: str) -> str | None:
        """The login an ``Authorization`` *header* proves; None when it proves none."""
        scheme, _, token = header.strip().partition(' ')
        if scheme.lower() not in {'token', 'bearer'} or not token.strip():
            return None
        key = hashlib.sha256(token.strip().encode()).hexdigest()
        now = self.clock()
        if (held := self._seen.get(key)) is not None and now - held[0] < self.ttl:
            return held[1]
        try:
            found = self.ask(self.base, token.strip())
        except (OSError, ValueError) as failed:
            emit(f'mail: the token check against {self.base} failed: {type(failed).__name__}', err=True)
            return None  # not cached: Gitea down is not a verdict on the token
        self._seen[key] = (now, found)
        return found


def _refuse(req: BaseHTTPRequestHandler, status: int, error: str) -> None:
    """Answer *error* after reading the body nobody asked for, up to :data:`BODY_MAX`.

    A connection closed on unread bytes is reset, and the client then reads "unreachable" in place of the refusal and
    its door (Windows, 2026-12-30).
    """
    req.rfile.read(min(int(req.headers.get('Content-Length') or 0), BODY_MAX))
    _answer(req, status, {'error': error})


def _answer(req: BaseHTTPRequestHandler, status: int, body: dict[str, Any]) -> None:
    data = json.dumps(body).encode()
    req.send_response(status)
    req.send_header('Content-Type', 'application/json')
    req.send_header('Content-Length', str(len(data)))
    req.end_headers()
    req.wfile.write(data)


def _body(req: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(req.headers.get('Content-Length') or 0)
    if length > BODY_MAX:
        msg = f'body over {BODY_MAX} bytes'
        raise ValueError(msg)
    found: Any = json.loads(req.rfile.read(length) or b'{}')
    if not isinstance(found, dict):
        msg = 'body must be one JSON object'
        raise TypeError(msg)
    return cast('dict[str, Any]', found)


def _post(store: MailStore, which: str, data: dict[str, Any], login: str) -> dict[str, Any]:
    if which == 'mail':
        if missing := [k for k in ('to', 'body', 'sender') if not str(data.get(k) or '').strip()]:
            msg = f'POST /mail needs {missing}'
            raise ValueError(msg)
        return {'id': store.append({k: str(data.get(k) or '') for k in ('to', 'body', 'sender', 'harness', 'reply_to')},
                                   login=login)}  # fmt: skip
    if which == 'receipts':
        if missing := [k for k in ('id', 'session') if not str(data.get(k) or '').strip()]:
            msg = f'POST /receipts needs {missing}'
            raise ValueError(msg)
        found = store.receipt(int(data['id']), session=str(data['session']), machine=str(data.get('machine') or ''),
                              login=login)  # fmt: skip
        return {'new': found}
    if not str(data.get('session') or '').strip():
        msg = 'POST /presence needs session'
        raise ValueError(msg)
    store.beat(data, login=login)
    return {'ok': True}


def _get(store: MailStore, which: str, query: dict[str, str]) -> dict[str, Any]:
    if which == 'presence':
        now = store.clock()
        return {'presence': store.present(now - PRESENT_S), 'addressees': store.addressees(),
                'harnesses': store.harnesses(now - HARNESS_S)}  # fmt: skip
    if which == 'receipts':
        return {'receipts': store.receipts(int(query.get('id') or 0))}
    after, wait = int(query.get('after') or 0), min(float(query.get('wait') or 0), WAIT_MAX_S)
    if names := {name for name in query.get('for', '').split(',') if name}:
        return {'newest': store.newest(names, after, wait=wait)}
    if not (to := query.get('to', '').strip()):
        msg = 'GET /mail needs ?to=<addressee>, or ?for=<addressee>,<addressee>...'
        raise ValueError(msg)
    found = store.since(to, after, wait=wait)
    return {'messages': found, 'cursor': found[-1]['id'] if found else after}


def handler(store: MailStore, auth: GiteaAuth) -> type[BaseHTTPRequestHandler]:
    """The request handler class answering :data:`PATHS` from *store*, every call authenticated by *auth*."""

    class Handler(BaseHTTPRequestHandler):
        def _serve(self, method: str) -> None:
            parts = urllib.parse.urlsplit(self.path)
            which = parts.path.rstrip('/').rsplit('/', 1)[-1]
            if which not in {'mail', 'presence', 'receipts'}:
                _refuse(self, 404, f'no such path {parts.path}; known: {list(PATHS)}')
                return
            if (login := auth.login(self.headers.get('Authorization') or '')) is None:
                _refuse(self, 401, UNAUTHENTICATED)
                return
            try:
                if method == 'POST':
                    _answer(self, 200, _post(store, which, _body(self), login))
                else:
                    _answer(self, 200, _get(store, which, dict(urllib.parse.parse_qsl(parts.query))))
            except (ValueError, TypeError, KeyError) as bad:
                _answer(self, 400, {'error': f'MAIL-REFUSED: {bad}'})

        def do_GET(self) -> None:
            self._serve('GET')

        def do_POST(self) -> None:
            self._serve('POST')

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002, ARG002 -- the base's signature
            return  # no bodies, no tokens in the journal

    return Handler


def ingest(store: MailStore, fallback: MailTransport) -> int:
    """Append each fallback-inbox message past its stored cursor once; how many were new."""
    new = 0
    for name in sorted(fallback.addressees()):
        messages, moved = fallback.since(name, store.ingest_cursor(name))
        for m in messages:
            row = {'to': name, 'body': m.body, 'sender': m.sender, 'harness': m.harness, 'reply_to': m.reply_to,
                   'at': m.at}  # fmt: skip
            new += store.append(row, login='gitea-ingest', origin=f'gitea:{m.id}') is not None
        store.mark_ingested(name, moved)
    return new


def serve(store: MailStore, auth: GiteaAuth, port: int, *, host: str = '127.0.0.1') -> ThreadingHTTPServer:
    """A bound (not yet serving) server; the caller runs ``serve_forever``."""
    server = ThreadingHTTPServer((host, port), handler(store, auth))
    server.daemon_threads = True
    return server


def _fallback(repo: str, token_file: str) -> MailTransport:
    from dev_lab.dev.forgework import Client  # noqa: PLC0415
    from dev_lab.dev.mailgitea import GiteaMailbox  # noqa: PLC0415

    return GiteaMailbox(Client(forge_of_url(repo), Path(token_file).read_text(encoding='utf-8').strip()))


def _ingesting(store: MailStore, fallback: MailTransport, every: float) -> None:
    while True:
        try:
            if new := ingest(store, fallback):
                emit(f'mail: ingested {new} fallback message(s)', flush=True)
        except Exception as failed:  # noqa: BLE001 -- a down forge is retried next period, never a dead server
            emit(f'mail: fallback ingest failed: {type(failed).__name__}: {failed}', err=True)
        time.sleep(every)


def until_upgraded(server: ThreadingHTTPServer, *, every: float, installed: Callable[[], str] = installed_sha) -> None:
    """Shut *server* down once the installed commit is no longer the one of this call; looked at each *every* s."""
    started = installed()
    while (now := installed()) in {started, 'uninstalled'}:  # an upgrade in progress has no package for a moment
        time.sleep(every)
    emit(f'mail: {started} -> {now} was installed; ending, the unit starts the new code', flush=True)
    server.shutdown()


def main(argv: Sequence[str] | None = None) -> int:
    """Serve until killed (the unit's ExecStart)."""
    p = argparse.ArgumentParser(prog='python -m dev_lab.ops.mailserve')
    p.add_argument('--port', type=int, required=True)
    p.add_argument('--state', required=True)
    p.add_argument('--gitea', required=True)
    p.add_argument('--auth-ttl', type=float, default=60.0)
    p.add_argument('--fallback-repo', default='')
    p.add_argument('--fallback-token-file', default='')
    p.add_argument('--ingest-every', type=float, default=60.0)
    args = p.parse_args(argv)
    store = MailStore(Path(args.state) / DB_NAME)
    if args.fallback_repo:
        fallback = _fallback(args.fallback_repo, args.fallback_token_file)
        threading.Thread(target=_ingesting, args=(store, fallback, args.ingest_every), daemon=True).start()
    server = serve(store, GiteaAuth(args.gitea, args.auth_ttl), args.port)
    emit(f'mail: serving {list(PATHS)} on 127.0.0.1:{args.port}, log {store.path}', flush=True)
    threading.Thread(target=until_upgraded, args=(server,), kwargs={'every': UPGRADE_LOOK_S}, daemon=True).start()
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

# the forge-a1 server mailbox and presence: devlab-host messaging slice 2 (PROPOSED)
__provenance__ = ('original',)

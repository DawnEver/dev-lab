"""THE RESIDENT HOOK SERVICE (PROPOSED; docs-src/dev/native-speed.md, stage 3): every hook call, no process per call.

On a box whose on-access scanner cannot be excluded every process start costs 0.2 s and every Python start 0.7-1.3 s,
and a command hook row is at least one of each per tool call. With :data:`~dev_lab.dev.hooktransport.HOOK_TRANSPORT`
``'http'`` the rows post the hook payload to this one long-lived process per user instead, which answers exactly what
the command rows answer: a shell call is judged by the SAME engine (``deny-commands.cjs --serve``, one resident node
per installed engine, against the checkout's own ``deny-rules.json`` read per call), every other row by the SAME
dispatcher body (:func:`dev_lab.dev.hookdispatch.dispatch`) over the same wiring. Nothing here decides a call.

LOOPBACK, ONE DECLARED PORT, ONE PER-USER TOKEN. The service binds :data:`~dev_lab.dev.hooktransport.SERVICE_HOST`
only; every request carries ``Authorization: Bearer <token>``, the token kept in :func:`state_path` (created once,
readable by its owner) and handed to the tool through the checkout's untracked ``.claude/settings.local.json``
``env`` (:func:`wire_token`). A request without it is never judged: a PreToolUse one is DENIED naming the cause and
the door (the wall teaches), any other is answered with a system message saying the same.

SLOW NEVER REFUSES, BROKEN DOES. No answer in time -- a service that is down, an engine past its wait -- lets the call
run (see ``HOOK_TRANSPORT``), and an engine past its wait says so. A broken engine here -- no node, no engine, no
rules, a crash -- refuses a shell call exactly as the command row's broken-guard branch does: the kit's repair
invocations pass, everything else is refused naming :data:`~dev_lab.dev._guard_repair.REPAIR_SEQUENCE`.

Verbs: ``serve`` runs the service in the foreground; ``start`` starts it detached unless one answers and waits for
its health, naming what it found if it never answers (the hand door, :data:`SERVICE_START`);
``session-start`` is the dispatcher row (:data:`~dev_lab.dev.agent_wiring.SERVICE_WIRE`): it writes the checkout's
token and launches the service detached WITHOUT waiting -- a cold service start (6 s on a scanned box) never fits the
row's budget; the launched service then loads the checkout's rows and engine before its first call
(:meth:`Service.warm`);
``health`` prints one status line and exits 0 when the service answers; ``stop`` asks it to exit.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import socket
import sys
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev.agent_wiring import LAUNCHER_REL
from dev_lab.dev.backgroundrun import detach_argv
from dev_lab.dev.claudelayout import CLAUDE_DIR, LOCAL_SETTINGS_ENTRY
from dev_lab.dev.hooktransport import SERVICE_BEARER_ENV, SERVICE_HOST, SERVICE_PORT

# The client verbs (start, session-start, health, stop) import no HTTP machinery: http.client and http.server cost
# 0.6 s of email-package imports on a scanned box, so the service (dev_lab.dev._hookservice) imports them and the
# client speaks raw HTTP/1.0.

__all__ = [
    'LOCAL_SETTINGS',
    'SERVICE_START',
    'checkout_of',
    'health',
    'json_object',
    'main',
    'session_start',
    'start',
    'state_path',
    'token',
    'wire_token',
]

#: The door that starts the service by hand; the session-start row runs the same verb.
SERVICE_START: Final = f'node "$CLAUDE_PROJECT_DIR/{LAUNCHER_REL}" -m dev_lab.dev.hookserve start'
#: The per-user state: ``{"token": ...}``, under the user's home, never in a checkout.
_STATE: Final = ('.config', 'dev-lab', 'hookserve.json')
#: Where the install hands the token to the tool: the checkout's untracked settings.
LOCAL_SETTINGS: Final = f'{CLAUDE_DIR}/{LOCAL_SETTINGS_ENTRY}'
#: The token's entropy in bytes (``token_urlsafe`` spells 32 bytes as 43 characters, so a shorter one is not ours).
_TOKEN_BYTES: Final = 32
_HEALTH_TIMEOUT_S: Final = 0.5
#: How long the hand door ``start`` waits for a service it started to answer: a cold start is 6 s on a scanned box.
_START_WAIT_S: float = 20.0


def state_path(home: Path | None = None) -> Path:
    """Where the per-user token lives: ``~/.config/dev-lab/hookserve.json``."""
    return (Path.home() if home is None else home).joinpath(*_STATE)


def token(home: Path | None = None) -> str:
    """The per-user token, created (owner-readable only) on first use."""
    path = state_path(home)
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        said = json.loads(path.read_text(encoding='utf-8'))['token']
        if isinstance(said, str) and len(said) >= _TOKEN_BYTES:
            return said
    path.parent.mkdir(parents=True, exist_ok=True)
    made = secrets.token_urlsafe(_TOKEN_BYTES)
    path.write_text(json.dumps({'token': made}) + '\n', encoding='utf-8')
    with contextlib.suppress(OSError):
        path.chmod(0o600)
    return made


def wire_token(root: Path, home: Path | None = None) -> str:
    """Write the token into *root*'s untracked ``.claude/settings.local.json`` ``env``; the action line."""
    path = root / LOCAL_SETTINGS
    try:
        text = path.read_text(encoding='utf-8') if path.is_file() else '{}'
    except OSError:
        text = ''
    settings = json_object(text)
    if settings is None:
        return f'hook service token NOT written: {path} is not a JSON object -- fix or delete it, then re-install'
    env = cast('dict[str, Any]', settings.setdefault('env', {}))
    want = token(home)
    if env.get(SERVICE_BEARER_ENV) == want:
        return f'hook service token already present: {path}'
    env[SERVICE_BEARER_ENV] = want
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
    return f'hook service token written: {path}'


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        return None


def json_object(text: str) -> dict[str, Any] | None:
    """*text* as a JSON object, else ``None``."""
    said = _json(text) if text else None
    return cast('dict[str, Any]', said) if isinstance(said, dict) else None


def checkout_of(payload: dict[str, Any]) -> Path:
    """The checkout the call belongs to: the git top level of the payload's ``cwd`` (an HTTP row has no env)."""
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    for candidate in (cwd, *cwd.parents):
        if (candidate / '.git').exists():
            return candidate
    return cwd


def _request(method: str, path: str, port: int, secret: str) -> int | None:
    """The HTTP status of one loopback request, spoken as raw HTTP/1.0; ``None`` when nothing answers."""
    head = f'{method} {path} HTTP/1.0\r\nHost: {SERVICE_HOST}\r\n'
    ask = f'{head}Authorization: Bearer {secret}\r\nContent-Length: 0\r\n\r\n'
    try:
        with socket.create_connection((SERVICE_HOST, port), timeout=_HEALTH_TIMEOUT_S) as connection:
            connection.sendall(ask.encode('ascii'))
            line = connection.makefile('rb').readline().decode('latin-1').split()
    except OSError:
        return None
    return int(line[1]) if len(line) > 1 and line[1].isdigit() else None  # 'HTTP/1.0 200 OK'


def _listening(port: int) -> bool:
    """Whether anything accepts a connection on loopback *port*."""
    try:
        with socket.create_connection((SERVICE_HOST, port), timeout=_HEALTH_TIMEOUT_S):
            return True
    except OSError:
        return False


def health(port: int = SERVICE_PORT, home: Path | None = None) -> bool:
    """Whether this user's service answers on *port*."""
    return _request('GET', '/health', port, token(home)) == HTTPStatus.OK


def _launch(port: int, root: Path | None) -> None:
    """Start ``serve`` detached, warming *root*'s rows once it listens; returns at once."""
    warm = ['--warm', str(root)] if root is not None else []
    detach_argv(Path.home(), ['-m', 'dev_lab.dev.hookserve', 'serve', '--port', str(port), *warm])


def start(port: int = SERVICE_PORT, home: Path | None = None, root: Path | None = None) -> tuple[bool, str]:
    """Start the service detached unless it answers, and wait for it; whether it answers, and the line saying so."""
    if health(port, home):
        return True, f'[hookserve] up on {SERVICE_HOST}:{port}'
    _launch(port, root)
    began = time.monotonic()
    while time.monotonic() - began < _START_WAIT_S:
        if health(port, home):
            return True, f'[hookserve] started on {SERVICE_HOST}:{port} in {time.monotonic() - began:.1f} s'
        time.sleep(0.1)
    found = (
        f"another process holds {SERVICE_HOST}:{port} and does not answer with this user's token (another user, or a "
        'stale service from an older token)'
        if _listening(port)
        else f'nothing listens on {SERVICE_HOST}:{port}: the started service exited or is still loading'
    )
    return False, (
        f'[hookserve] NOT UP after {_START_WAIT_S:g} s: {found}; every PreToolUse call is refused until it answers -- '
        f'door: {SERVICE_START}; to see why, run it with serve in the foreground'
    )


def session_start(port: int, root: Path) -> str | None:
    """The session-start row: write *root*'s token and launch the service without waiting; the message, if any."""
    wired = wire_token(root)
    if health(port):
        return f'[hookserve] up on {SERVICE_HOST}:{port}; {wired}' if 'written' in wired.split(':', 1)[0] else None
    _launch(port, root)
    return (
        f'[hookserve] starting on {SERVICE_HOST}:{port} (detached; a cold start takes seconds, and a tool call before '
        f'it answers is refused -- if it never comes up, door: {SERVICE_START}); {wired}'
    )


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.hookserve serve|start|session-start|health|stop [--port N]``."""
    args = list(sys.argv[1:] if argv is None else argv)
    port = SERVICE_PORT
    if '--port' in args:
        at = args.index('--port')
        port = int(args[at + 1])
        del args[at : at + 2]
    match args:
        case ['serve'] | ['serve', '--warm', _]:
            from dev_lab.dev._hookservice import serve  # noqa: PLC0415 -- never a client verb's import

            code = serve(port, warm=None if args[-1] == 'serve' else Path(args[-1]))
        case ['start']:
            up, said = start(port, root=checkout_of({}))
            emit(said, err=not up)
            code = 0 if up else 1
        case ['session-start']:
            said = session_start(port, checkout_of(json_object(sys.stdin.read()) or {}))
            if said:
                emit(json.dumps({'systemMessage': said}))
            code = 0
        case ['health']:
            up = health(port)
            emit(f'[hookserve] {"up" if up else "NOT UP"} on {SERVICE_HOST}:{port}', err=not up)
            code = 0 if up else 1
        case ['stop']:
            code = 0 if _request('POST', '/stop', port, token()) == HTTPStatus.OK else 1
        case _:
            emit('usage: python -m dev_lab.dev.hookserve serve|start|session-start|health|stop [--port N]', err=True)
            code = 2
    return code


if __name__ == '__main__':
    raise SystemExit(main())

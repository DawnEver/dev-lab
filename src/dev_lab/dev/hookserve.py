"""THE RESIDENT HOOK SERVICE (PROPOSED; docs-src/dev/native-speed.md, stage 3): every hook call, no process per call.

On a box whose on-access scanner cannot be excluded every process start costs 0.2 s and every Python start 0.7-1.3 s,
and a command hook row is at least one of each per tool call. With :data:`~dev_lab.dev.agent_wiring.HOOK_TRANSPORT`
``'http'`` the rows post the hook payload to this one long-lived process per user instead, which answers exactly what
the command rows answer: a shell call is judged by the SAME engine (``deny-commands.cjs --serve``, one resident node
per installed engine, against the checkout's own ``deny-rules.json`` read per call), every other row by the SAME
dispatcher body (:func:`dev_lab.dev.hookdispatch.dispatch`) over the same wiring. Nothing here decides a call.

LOOPBACK, ONE DECLARED PORT, ONE PER-USER TOKEN. The service binds :data:`~dev_lab.dev.agent_wiring.SERVICE_HOST`
only; every request carries ``Authorization: Bearer <token>``, the token kept in :func:`state_path` (created once,
readable by its owner) and handed to the tool through the checkout's untracked ``.claude/settings.local.json``
``env`` (:func:`wire_token`). A request without it is never judged: a PreToolUse one is DENIED naming the cause and
the door (the wall teaches), any other is answered with a system message saying the same.

FAIL CLOSED WHEN DOWN is the rows' half (``onFailure: block`` on PreToolUse, see ``HOOK_TRANSPORT``); this module's
half is that a broken engine here -- no node, no engine, no rules, a crash -- refuses a shell call exactly as the
command row's broken-guard branch does: the kit's repair invocations pass, everything else is refused naming
:data:`~dev_lab.dev._guard_repair.REPAIR_SEQUENCE`.

Verbs: ``serve`` runs the service in the foreground; ``start`` starts it detached unless one answers and waits for
its health (the hand door, :data:`~dev_lab.dev.agent_wiring.SERVICE_START`); ``session-start`` is the dispatcher row
(:data:`~dev_lab.dev.agent_wiring.SERVICE_WIRE`) doing the same and writing the checkout's token, once per session;
``health`` prints one status line and exits 0 when the service answers; ``stop`` asks it to exit.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev._guard_repair import REPAIR_PATTERN, REPAIR_SEQUENCE
from dev_lab.dev.agent_wiring import (
    ENGINE_REL,
    RULES_REL,
    SERVICE_HOST,
    SERVICE_PORT,
    SERVICE_START,
    SERVICE_TOKEN_ENV,
    SHELL_TOOLS,
)

__all__ = ['Service', 'health', 'main', 'merged', 'state_path', 'token', 'wire_token']

#: The per-user state: ``{"token": ...}``, under the user's home, never in a checkout.
_STATE: Final = ('.config', 'dev-lab', 'hookserve.json')
_LOCAL_SETTINGS: Final = '.claude/settings.local.json'
_HEALTH_TIMEOUT_S: Final = 0.5
#: How long ``start`` waits for a service it started to answer: inside the session-start guard's budget.
_START_WAIT_S: Final = 3.0
_ENGINE_WAIT_S: Final = 4.0


def state_path(home: Path | None = None) -> Path:
    """Where the per-user token lives: ``~/.config/dev-lab/hookserve.json``."""
    return (Path.home() if home is None else home).joinpath(*_STATE)


def token(home: Path | None = None) -> str:
    """The per-user token, created (owner-readable only) on first use."""
    path = state_path(home)
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        said = json.loads(path.read_text(encoding='utf-8'))['token']
        if isinstance(said, str) and len(said) >= 32:  # noqa: PLR2004 -- a token_urlsafe(32) is 43 characters
            return said
    path.parent.mkdir(parents=True, exist_ok=True)
    made = secrets.token_urlsafe(32)
    path.write_text(json.dumps({'token': made}) + '\n', encoding='utf-8')
    with contextlib.suppress(OSError):
        path.chmod(0o600)
    return made


def wire_token(root: Path, home: Path | None = None) -> str:
    """Write the token into *root*'s untracked ``.claude/settings.local.json`` ``env``; the action line."""
    path = root / _LOCAL_SETTINGS
    try:
        text = path.read_text(encoding='utf-8') if path.is_file() else '{}'
    except OSError:
        text = ''
    settings = _object(text)
    if settings is None:
        return f'hook service token NOT written: {path} is not a JSON object -- fix or delete it, then re-install'
    env = cast('dict[str, Any]', settings.setdefault('env', {}))
    want = token(home)
    if env.get(SERVICE_TOKEN_ENV) == want:
        return f'hook service token already present: {path}'
    env[SERVICE_TOKEN_ENV] = want
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
    return f'hook service token written: {path}'


def merged(first: str, second: str) -> str:
    """Two answers to one event as one: a refusal wins; else the contexts and system messages join."""
    answers = [parsed for text in (first, second) if (parsed := _object(text)) is not None]
    if len(answers) < 2:  # noqa: PLR2004 -- nothing to merge
        return first or second
    for one in answers:
        specific = cast('dict[str, Any]', one.get('hookSpecificOutput') or {})
        if specific.get('permissionDecision') == 'deny' or one.get('decision') == 'block':
            return json.dumps(one)
    out: dict[str, Any] = {}
    for one in answers:
        for key, value in one.items():
            if key == 'hookSpecificOutput' and isinstance(value, dict):
                specific = cast('dict[str, Any]', out.setdefault(key, {}))
                for inner, said in cast('dict[str, Any]', value).items():
                    if inner == 'additionalContext' and specific.get(inner):
                        specific[inner] = f'{specific[inner]}\n{said}'
                    else:
                        specific.setdefault(inner, said)
            elif key == 'systemMessage' and out.get(key):
                out[key] = f'{out[key]}\n{value}'
            else:
                out.setdefault(key, value)
    return json.dumps(out)


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _object(text: str) -> dict[str, Any] | None:
    """*text* as a JSON object, else ``None``."""
    said = _json(text) if text else None
    return cast('dict[str, Any]', said) if isinstance(said, dict) else None


def _deny(reason: str) -> str:
    output = {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': reason}
    return json.dumps({'hookSpecificOutput': output})


class _Engine:
    """One resident ``node deny-commands.cjs --serve`` for one installed engine file, restarted when it changes."""

    def __init__(self, engine: Path) -> None:
        self.engine = engine
        self._stamp = engine.stat().st_mtime_ns
        node = shutil.which('node')
        if node is None:
            msg = 'no node on PATH'
            raise OSError(msg)
        self._child: subprocess.Popen[str] = _door.popen(
            [node, str(engine), '--serve'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
        )

    def fresh(self) -> bool:
        with contextlib.suppress(OSError):
            return self._child.poll() is None and self.engine.stat().st_mtime_ns == self._stamp
        return False

    def judge(self, payload: dict[str, Any], rules: Path) -> str:
        child = self._child
        if child.stdin is None or child.stdout is None:
            msg = 'the engine has no pipes'
            raise OSError(msg)
        child.stdin.write(json.dumps({'rules': str(rules), 'input': payload}) + '\n')
        child.stdin.flush()
        line: list[str] = []
        reader = threading.Thread(target=lambda: line.append(child.stdout.readline() if child.stdout else ''))
        reader.start()
        reader.join(_ENGINE_WAIT_S)
        if not line or not line[0]:
            self.close()
            msg = 'the engine answered nothing' if line else f'the engine took over {_ENGINE_WAIT_S:g} s'
            raise OSError(msg)
        said = json.loads(line[0])
        if 'error' in said:
            msg = f'the engine crashed: {str(said["error"]).splitlines()[0]}'
            raise OSError(msg)
        return str(said.get('answer') or '')

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._child.kill()


class Service:
    """The loaded engine processes and the dispatcher, answering one hook call at a time."""

    def __init__(self, secret: str) -> None:
        """A service answering calls that carry *secret*; no engine starts before its first shell call."""
        self.secret = secret
        self._engines: dict[Path, _Engine] = {}
        self._lock = threading.Lock()

    def answer(self, event: str, text: str, authorization: str) -> str:
        """The body for *event*'s call with payload *text*: the JSON the command row would print, or ``''``."""
        if not secrets.compare_digest(authorization, f'Bearer {self.secret}'):
            return self._unauthorized(event)
        payload = _object(text)
        if payload is None:
            return ''
        with self._lock:
            root = _root(payload)
            said = self._shell(payload, root) if event == 'PreToolUse' else ''
            if _denied(said):
                return said
            return merged(said, self._dispatch(event, text, root))

    @staticmethod
    def _unauthorized(event: str) -> str:
        why = (
            f'the resident hook service refused a call without its token (${SERVICE_TOKEN_ENV} is unset or stale in '
            f'this session), so nothing judged it -- door: run {SERVICE_START}, which writes the token into '
            f'{_LOCAL_SETTINGS}, then restart the session'
        )
        return _deny(why) if event == 'PreToolUse' else json.dumps({'systemMessage': f'[hook] {why}'})

    def _shell(self, payload: dict[str, Any], root: Path) -> str:
        if payload.get('tool_name') not in SHELL_TOOLS:
            return ''
        engine, rules = root / ENGINE_REL, root / RULES_REL
        try:
            if not (engine.is_file() and rules.is_file()):
                msg = f'no engine at {engine.as_posix()} or no rules at {rules.as_posix()}'
                raise OSError(msg)  # noqa: TRY301 -- the one broken-guard branch below
            resident = self._engines.get(engine)
            if resident is None or not resident.fresh():
                if resident is not None:
                    resident.close()
                resident = self._engines[engine] = _Engine(engine)
            return resident.judge(payload, rules)
        except (OSError, ValueError) as broken:
            self._engines.pop(engine, None)
            command = str(cast('dict[str, Any]', payload.get('tool_input') or {}).get('command') or '')
            if re.search(REPAIR_PATTERN, command.strip()):
                return ''
            return _deny(f'agent-guard: {broken} -- refused (fail closed); repair: {REPAIR_SEQUENCE}')

    @staticmethod
    def _dispatch(event: str, text: str, root: Path) -> str:
        from dev_lab.dev.hookdispatch import dispatch  # noqa: PLC0415 -- the dispatcher's imports, once per service

        os.environ['CLAUDE_PROJECT_DIR'] = str(root)  # the dispatcher and its rows read the session's checkout here
        said, notes = dispatch(event, text)
        if notes:
            emit(notes, err=True)
        return said

    def close(self) -> None:
        """Stop every resident engine."""
        for engine in self._engines.values():
            engine.close()


def _denied(said: str) -> bool:
    parsed = _object(said) or {}
    specific = cast('dict[str, Any]', parsed.get('hookSpecificOutput') or {})
    return specific.get('permissionDecision') == 'deny'


def _root(payload: dict[str, Any]) -> Path:
    """The checkout the call belongs to: the git top level of the payload's ``cwd`` (an HTTP row has no env)."""
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    for candidate in (cwd, *cwd.parents):
        if (candidate / '.git').exists():
            return candidate
    return cwd


def _handler(service: Service, stopped: threading.Event) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's name
            pass

        def _reply(self, body: str, status: int = 200) -> None:
            data = body.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path == '/health' and self.headers.get('Authorization') == f'Bearer {service.secret}':
                self._reply(json.dumps({'pid': os.getpid()}))
            else:
                self._reply('', 404)

        def do_POST(self) -> None:
            length = int(self.headers.get('Content-Length') or 0)
            text = self.rfile.read(length).decode('utf-8', errors='replace')
            authorization = self.headers.get('Authorization') or ''
            if self.path == '/stop' and authorization == f'Bearer {service.secret}':
                self._reply('{}')
                stopped.set()
                return
            event = self.path.split('?', 1)[0].removeprefix('/hook/')
            try:
                body = service.answer(event, text, authorization)
            except Exception as crashed:  # noqa: BLE001 -- a crash answers, never kills the service
                body = _deny(f'the resident hook service crashed: {crashed!r}') if event == 'PreToolUse' else ''
            self._reply(body)

    return Handler


def serve(port: int = SERVICE_PORT, home: Path | None = None) -> int:
    """Run the service on loopback *port* until stopped."""
    service = Service(token(home))
    stopped = threading.Event()
    try:
        server = HTTPServer((SERVICE_HOST, port), _handler(service, stopped))
    except OSError as taken:
        emit(f'[hookserve] cannot listen on {SERVICE_HOST}:{port}: {taken}', err=True)
        return 1
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    stopped.wait()
    server.shutdown()
    service.close()
    return 0


def _request(method: str, path: str, port: int, secret: str) -> int | None:
    connection = http.client.HTTPConnection(SERVICE_HOST, port, timeout=_HEALTH_TIMEOUT_S)
    try:
        connection.request(method, path, headers={'Authorization': f'Bearer {secret}'})
        return connection.getresponse().status
    except OSError:
        return None
    finally:
        connection.close()


def health(port: int = SERVICE_PORT, home: Path | None = None) -> bool:
    """Whether this user's service answers on *port*."""
    return _request('GET', '/health', port, token(home)) == 200  # noqa: PLR2004 -- HTTP OK


def start(port: int = SERVICE_PORT, home: Path | None = None) -> tuple[bool, str]:
    """Start the service detached unless it answers; whether it answers now, and the line saying so."""
    if health(port, home):
        return True, f'[hookserve] up on {SERVICE_HOST}:{port}'
    from dev_lab.dev.backgroundrun import detach_argv  # noqa: PLC0415 -- only when a start is needed

    detach_argv(Path.home(), ['-m', 'dev_lab.dev.hookserve', 'serve', '--port', str(port)])
    deadline = time.monotonic() + _START_WAIT_S
    while time.monotonic() < deadline:
        if health(port, home):
            return True, f'[hookserve] started on {SERVICE_HOST}:{port}'
        time.sleep(0.1)
    return False, (
        f'[hookserve] NOT UP: the resident hook service did not answer on {SERVICE_HOST}:{port} within '
        f'{_START_WAIT_S:g} s, so every PreToolUse call is refused until it does (another user may hold the port) -- '
        f'door: {SERVICE_START}; to see why, run it with serve in the foreground'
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
        case ['serve']:
            return serve(port)
        case ['start']:
            up, said = start(port)
            emit(said, err=not up)
            return 0 if up else 1
        case ['session-start']:
            root = _root(_object(sys.stdin.read()) or {})
            wired = wire_token(root)
            up, said = start(port)
            if 'written' in wired.split(':', 1)[0] or not up:
                emit(json.dumps({'systemMessage': f'{said}; {wired}'}))
            return 0
        case ['health']:
            up = health(port)
            emit(f'[hookserve] {"up" if up else "NOT UP"} on {SERVICE_HOST}:{port}', err=not up)
            return 0 if up else 1
        case ['stop']:
            return 0 if _request('POST', '/stop', port, token()) == 200 else 1  # noqa: PLR2004 -- HTTP OK
        case _:
            emit('usage: python -m dev_lab.dev.hookserve serve|start|session-start|health|stop [--port N]', err=True)
            return 2


if __name__ == '__main__':
    raise SystemExit(main())

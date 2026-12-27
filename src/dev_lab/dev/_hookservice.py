"""THE RESIDENT HOOK SERVICE ITSELF: the loaded engines, the dispatcher and the loopback HTTP server.

The service half of :mod:`dev_lab.dev.hookserve` (whose docstring is the design): imported only by its ``serve``
verb, so the client verbs (start, session-start, health, stop) never pay for ``http.server``, the dispatcher or the
engine's process machinery. Nothing here decides a call: a shell call goes to the SAME engine
(``deny-commands.cjs --serve``), every other row to the SAME dispatcher body the command rows run.
"""

from __future__ import annotations

import contextlib
import hmac
import importlib
import json
import os
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev._guard_repair import REPAIR_PATTERN, REPAIR_SEQUENCE
from dev_lab.dev.agent_wiring import ENGINE_REL, RULES_REL, SHELL_TOOLS, declared
from dev_lab.dev.harness import enter_project
from dev_lab.dev.hookdispatch import dispatch, routed, run_module
from dev_lab.dev.hookserve import LOCAL_SETTINGS, SERVICE_START, checkout_of, json_object, token
from dev_lab.dev.hooktransport import SERVICE_BEARER_ENV, SERVICE_HOST, SERVICE_PORT

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['Service', 'merged', 'serve']

_ENGINE_WAIT_S: Final = 4.0
#: How many Python questions one judgment may put before it counts as a broken engine.
_ENGINE_ASKS: Final = 16


def merged(first: str, second: str) -> str:
    """Two answers to one event as one: a refusal wins; else the contexts and system messages join."""
    answers = [parsed for text in (first, second) if (parsed := json_object(text)) is not None]
    if len(answers) <= 1:  # nothing to merge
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


def _deny(reason: str) -> str:
    output = {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': reason}
    return json.dumps({'hookSpecificOutput': output})


class _TooSlow(OSError):
    """The engine gave no answer in its wait: the call runs unchecked (user ruling 2026-12-27)."""


class _Engine:
    """One resident ``node deny-commands.cjs --serve`` for one installed engine file, restarted when it changes."""

    def __init__(self, engine: Path, node: str | None) -> None:
        self.engine = engine
        self._stamp = engine.stat().st_mtime_ns
        node = node or shutil.which('node')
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

    def judge(self, payload: dict[str, Any], rules: Path, ask: Callable[[dict[str, Any]], dict[str, Any]]) -> str:
        """The engine's answer on *payload*; each Python question it puts (``{"ask"}``) is answered by *ask*."""
        answers: dict[str, dict[str, Any]] = {}
        for _ in range(_ENGINE_ASKS):
            said = self._round({'rules': str(rules), 'input': payload, 'answers': answers})
            spec = said.get('ask')
            if not isinstance(spec, dict):
                return str(said.get('answer') or '')
            answers[str(cast('dict[str, Any]', spec)['key'])] = ask(cast('dict[str, Any]', spec))
        msg = f'the engine asked more than {_ENGINE_ASKS} questions'
        raise OSError(msg)

    def _round(self, request: dict[str, Any]) -> dict[str, Any]:
        child = self._child
        if child.stdin is None or child.stdout is None:
            msg = 'the engine has no pipes'
            raise OSError(msg)
        child.stdin.write(json.dumps(request) + '\n')
        child.stdin.flush()
        line: list[str] = []
        reader = threading.Thread(target=lambda: line.append(child.stdout.readline() if child.stdout else ''))
        reader.start()
        reader.join(_ENGINE_WAIT_S)
        if not line or not line[0]:
            self.close()
            if not line:
                msg = f'the engine took over {_ENGINE_WAIT_S:g} s'
                raise _TooSlow(msg)
            msg = 'the engine answered nothing'
            raise OSError(msg)
        said = cast('dict[str, Any]', json.loads(line[0]))
        if 'error' in said:
            msg = f'the engine crashed: {str(said["error"]).splitlines()[0]}'
            raise OSError(msg)
        return said

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._child.kill()


class Service:
    """The loaded engine processes and the dispatcher, answering one hook call at a time."""

    def __init__(self, secret: str, node: str | None = None) -> None:
        """A service answering calls that carry *secret*; no engine starts before its first shell call.

        *node* runs the engine (default: the ``node`` on ``PATH``).
        """
        self.secret = secret
        self._node = node
        self._engines: dict[Path, _Engine] = {}
        self._lock = threading.Lock()

    def answer(self, event: str, text: str, authorization: str) -> str:
        """The body for *event*'s call with payload *text*: the JSON the command row would print, or ``''``."""
        if not hmac.compare_digest(authorization, f'Bearer {self.secret}'):
            return self._unauthorized(event)
        payload = json_object(text)
        if payload is None:
            return ''
        with self._lock:
            root = checkout_of(payload)
            said = self._shell(payload, root) if event == 'PreToolUse' else ''
            if _denied(said):
                return said
            return merged(said, self._dispatch(event, text, root))

    @staticmethod
    def _unauthorized(event: str) -> str:
        why = (
            f'the resident hook service refused a call without its token (${SERVICE_BEARER_ENV} is unset or stale in '
            f'this session), so nothing judged it -- door: run {SERVICE_START}, which writes the token into '
            f'{LOCAL_SETTINGS}, then restart the session'
        )
        return _deny(why) if event == 'PreToolUse' else json.dumps({'systemMessage': f'[hook] {why}'})

    def warm(self, root: Path) -> None:
        """Load *root*'s row modules, the modules its engine asks, and the engine now: the first call pays for none."""
        names: list[str] = []
        with contextlib.suppress(Exception):  # a row that cannot load fails at its call, naming why
            names += [wire.module for wire in declared(root)]
        with contextlib.suppress(OSError):  # the modules the engine asks (askPython), read from the engine itself
            names += re.findall(r"askPython\(python, \['-m', '([\w.]+)'", (root / ENGINE_REL).read_text('utf-8'))
        with contextlib.suppress(OSError, ValueError):  # and the ones its rules name as judges (``asks``)
            rules = cast('list[object]', json.loads((root / RULES_REL).read_text('utf-8')))
            asks = [cast('dict[str, object]', rule).get('asks') for rule in rules if isinstance(rule, dict)]
            names += [str(one) for one in asks if one]
        for name in dict.fromkeys(names):
            with contextlib.suppress(Exception):
                importlib.import_module(name)
        with self._lock, contextlib.suppress(OSError, ValueError):
            self._resident(root / ENGINE_REL)

    @staticmethod
    def _ask(spec: dict[str, Any]) -> dict[str, Any]:
        """The engine's ``python -m <module> <argv>`` question, run in-process: what ``spawnSync`` would have read."""
        timeout = float(spec.get('timeout') or 15000) / 1000
        with routed():
            argv = [str(one) for one in cast('list[object]', spec.get('argv') or [])]
            code, out, err = run_module(str(spec['module']), argv, str(spec.get('input') or ''), timeout)
        said: dict[str, Any] = {'status': code, 'stdout': out, 'stderr': err}
        if code is None:
            said['error'] = f'timed out after {timeout:g} s'
        return said

    def _resident(self, engine: Path) -> _Engine:
        resident = self._engines.get(engine)
        if resident is None or not resident.fresh():
            if resident is not None:
                resident.close()
            resident = self._engines[engine] = _Engine(engine, self._node)
        return resident

    def _shell(self, payload: dict[str, Any], root: Path) -> str:
        if payload.get('tool_name') not in SHELL_TOOLS:
            return ''
        engine, rules = root / ENGINE_REL, root / RULES_REL
        if not (engine.is_file() and rules.is_file()):
            return self._broken(payload, engine, f'no engine at {engine.as_posix()} or no rules at {rules.as_posix()}')
        try:
            return self._resident(engine).judge(payload, rules, self._ask)
        except _TooSlow as slow:
            self._engines.pop(engine, None)
            return json.dumps({'systemMessage': f'[hook] {slow}, so this command ran unchecked'})
        except (OSError, ValueError) as broken:
            return self._broken(payload, engine, str(broken))

    def _broken(self, payload: dict[str, Any], engine: Path, why: str) -> str:
        """A guard that cannot judge refuses the call, its repair excepted (fail closed)."""
        self._engines.pop(engine, None)
        command = str(cast('dict[str, Any]', payload.get('tool_input') or {}).get('command') or '')
        if re.search(REPAIR_PATTERN, command.strip()):
            return ''
        return _deny(f'agent-guard: {why} -- refused (fail closed); repair: {REPAIR_SEQUENCE}')

    @staticmethod
    def _dispatch(event: str, text: str, root: Path) -> str:
        enter_project(str(root))  # the dispatcher and its rows read the session's checkout from the harness context
        said, notes = dispatch(event, text)
        if notes:
            emit(notes, err=True)
        return said

    def close(self) -> None:
        """Stop every resident engine."""
        for engine in self._engines.values():
            engine.close()


def _denied(said: str) -> bool:
    parsed = json_object(said) or {}
    specific = cast('dict[str, Any]', parsed.get('hookSpecificOutput') or {})
    return specific.get('permissionDecision') == 'deny'


def _handler(service: Service, stopped: threading.Event) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: object, **_kwargs: object) -> None:
            """Silent: the service answers its caller and logs nothing per request."""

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
            event = self.path.split('?', 1)[0].removeprefix('/hook/').split('/', 1)[0]  # the tail names the door
            try:
                body = service.answer(event, text, authorization)
            except Exception as crashed:  # noqa: BLE001 -- a crash answers, never kills the service
                body = _deny(f'the resident hook service crashed: {crashed!r}') if event == 'PreToolUse' else ''
            self._reply(body)

    return Handler


def serve(port: int = SERVICE_PORT, home: Path | None = None, warm: Path | None = None) -> int:
    """Run the service on loopback *port* until stopped; with *warm*, load that checkout's rows once listening."""
    service = Service(token(home))
    stopped = threading.Event()
    try:
        server = HTTPServer((SERVICE_HOST, port), _handler(service, stopped))
    except OSError as taken:
        emit(f'[hookserve] cannot listen on {SERVICE_HOST}:{port}: {taken}', err=True)
        return 1
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    if warm is not None:
        threading.Thread(target=service.warm, args=(warm,), daemon=True).start()
    stopped.wait()
    server.shutdown()
    service.close()
    return 0

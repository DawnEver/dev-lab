"""``dev_lab.dev.hookserve`` -- the resident hook service answers what the command rows answer, and fails closed.

The engine is DRIVEN, never modeled: the service's verdict on a shell call is compared with the one-shot engine's
(:func:`dev_lab.dev.agenthooks.run_engine`) on this checkout's installed engine and rules.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import hookserve
from dev_lab.dev.agent_wiring import (
    ENGINE_REL,
    HOOK_COMMAND,
    HOST_WIRE,
    RULES_REL,
    SERVICE_TOKEN_ENV,
    host_url,
    rows,
    service_url,
)
from dev_lab.dev.agenthooks import run_engine
from dev_lab.dev.jsrun import node_path

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[1]
DENIED = 'git stash'  # AGENT-GUARD: the shared deny machinery refuses a stash
ALLOWED = 'ls -la'
SECRET = 'x' * 43


def _shell(command: str, cwd: Path = REPO) -> str:
    payload = {
        'hook_event_name': 'PreToolUse',
        'tool_name': 'Bash',
        'tool_input': {'command': command},
        'cwd': str(cwd),
        'dev_lab_metrics_root': '',
        'dev_lab_live_run_absent': True,
    }
    return json.dumps(payload)


def _reason(body: str) -> str | None:
    if not body:
        return None
    return json.loads(body).get('hookSpecificOutput', {}).get('permissionDecisionReason')


@pytest.fixture
def service() -> Iterator[hookserve.Service]:
    one = hookserve.Service(SECRET, str(node_path()))
    yield one
    one.close()


class TestTheServiceJudgesAsTheEngine:
    def test_a_denied_shell_call_is_denied_with_the_engines_words(self, service: hookserve.Service) -> None:
        engine = run_engine(REPO / ENGINE_REL, DENIED, REPO / RULES_REL, cwd=REPO, live_run=False)
        assert engine is not None
        assert _reason(service.answer('PreToolUse', _shell(DENIED), f'Bearer {SECRET}')) == engine

    def test_an_allowed_shell_call_answers_nothing(self, service: hookserve.Service) -> None:
        assert run_engine(REPO / ENGINE_REL, ALLOWED, REPO / RULES_REL, cwd=REPO, live_run=False) is None
        assert service.answer('PreToolUse', _shell(ALLOWED), f'Bearer {SECRET}') == ''

    def test_one_resident_engine_judges_call_after_call(self, service: hookserve.Service) -> None:
        for _ in range(3):
            assert _reason(service.answer('PreToolUse', _shell(DENIED), f'Bearer {SECRET}'))
            assert service.answer('PreToolUse', _shell(ALLOWED), f'Bearer {SECRET}') == ''


class TestItFailsClosed:
    def test_a_call_without_the_token_is_denied_naming_the_door(self, service: hookserve.Service) -> None:
        reason = _reason(service.answer('PreToolUse', _shell(ALLOWED), 'Bearer wrong'))
        assert reason is not None
        assert SERVICE_TOKEN_ENV in reason
        assert 'dev_lab.dev.hookserve start' in reason

    def test_a_non_guard_event_without_the_token_says_so_without_judging(self, service: hookserve.Service) -> None:
        said = json.loads(service.answer('Stop', '{}', ''))
        assert 'hookserve start' in said['systemMessage']

    def test_a_checkout_without_an_engine_refuses_all_but_the_repair(
        self, service: hookserve.Service, tmp_path: Path
    ) -> None:
        (tmp_path / '.git').mkdir()
        reason = _reason(service.answer('PreToolUse', _shell(ALLOWED, tmp_path), f'Bearer {SECRET}'))
        assert reason is not None
        assert 'fail closed' in reason
        assert 'agent_guard --install' in reason
        repair = 'node .claude/hooks/py.cjs -m dev_lab.dev.agent_guard --install'
        assert service.answer('PreToolUse', _shell(repair, tmp_path), f'Bearer {SECRET}') == ''


class TestAnswersMerge:
    def test_a_refusal_wins(self) -> None:
        deny = json.dumps({'hookSpecificOutput': {'permissionDecision': 'deny', 'permissionDecisionReason': 'no'}})
        hint = json.dumps({'hookSpecificOutput': {'additionalContext': 'a'}})
        assert json.loads(hookserve.merged(hint, deny)) == json.loads(deny)

    def test_contexts_join(self) -> None:
        one = json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': 'a'}})
        two = json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': 'b'}})
        assert json.loads(hookserve.merged(one, two))['hookSpecificOutput']['additionalContext'] == 'a\nb'

    def test_one_side_empty_is_the_other(self) -> None:
        assert hookserve.merged('', '{"a": 1}') == '{"a": 1}'


class TestTheRenderedHttpRows:
    def test_every_pre_tool_use_row_posts_and_blocks_on_failure(self) -> None:
        pre = [row for row in rows(transport='http') if row.event == 'PreToolUse']
        assert pre
        for row in pre:
            hook = row.hook()
            assert hook['type'] == 'http'
            assert hook['url'] == service_url('PreToolUse')
            assert hook['onFailure'] == 'block'
            assert hook['allowedEnvVars'] == [SERVICE_TOKEN_ENV]

    def test_the_session_start_stays_a_command_and_the_rest_post_failing_open(self) -> None:
        for row in rows(transport='http'):
            hook = row.hook()
            if row.event == 'SessionStart':
                assert hook['type'] == 'command'
            elif row.event != 'PreToolUse':
                assert hook['type'] == 'http'
                assert 'onFailure' not in hook

    def test_the_default_transport_renders_todays_command_rows(self) -> None:
        assert all(row.hook()['type'] == 'command' for row in rows())

    def test_the_url_names_the_door_as_a_readable_path(self) -> None:
        url = service_url('PreToolUse')
        assert url.endswith('/hook/PreToolUse/if-down/run/dev_lab.dev.hookserve/start')
        assert '?' not in url
        assert '+' not in url


class TestTheRenderedHostRows:
    def test_only_the_shell_row_posts_to_the_host_and_blocks_on_failure(self) -> None:
        posted = [row for row in rows(transport='host') if row.url]
        assert [(row.event, row.matcher) for row in posted] == [('PreToolUse', 'Bash|PowerShell')]
        hook = posted[0].hook()
        assert hook['url'] == host_url('PreToolUse')
        assert hook['onFailure'] == 'block'
        assert hook['allowedEnvVars'] == [SERVICE_TOKEN_ENV]

    def test_every_other_row_stays_its_command_and_a_session_start_starts_the_host(self) -> None:
        host = [row for row in rows(transport='host') if not row.url]
        command = [row for row in rows(transport='command') if row.command != HOOK_COMMAND]
        assert [row for row in host if row.command != HOST_WIRE] == command
        assert [row.event for row in host if row.command == HOST_WIRE] == ['SessionStart']

    def test_the_host_url_names_its_door_as_a_readable_path(self) -> None:
        assert host_url('PreToolUse').endswith('/hook/PreToolUse/if-down/run/dev_lab.dev.devlabhost/start')


class TestTheEngineOnlyAnswer:
    def test_it_is_the_engines_verdict_without_the_dispatcher(
        self, service: hookserve.Service, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_dispatch(*_args: object) -> str:
            msg = 'the dispatcher ran under engine_only'
            raise AssertionError(msg)

        monkeypatch.setattr(hookserve.Service, '_dispatch', staticmethod(no_dispatch))
        assert _reason(service.answer('PreToolUse', _shell(DENIED), f'Bearer {SECRET}', engine_only=True))
        assert service.answer('PreToolUse', _shell(ALLOWED), f'Bearer {SECRET}', engine_only=True) == ''


class TestTheToken:
    def test_it_is_made_once_and_kept(self, tmp_path: Path) -> None:
        first = hookserve.token(tmp_path)
        assert len(first) >= 32
        assert hookserve.token(tmp_path) == first
        assert hookserve.state_path(tmp_path).is_file()

    def test_it_is_written_into_the_local_settings_once(self, tmp_path: Path) -> None:
        home, root = tmp_path / 'home', tmp_path / 'repo'
        local = root / '.claude' / 'settings.local.json'
        local.parent.mkdir(parents=True)
        local.write_text('{"permissions": {"allow": ["x"]}}', encoding='utf-8')
        assert 'written' in hookserve.wire_token(root, home)
        settings = json.loads(local.read_text(encoding='utf-8'))
        assert settings['env'][SERVICE_TOKEN_ENV] == hookserve.token(home)
        assert settings['permissions'] == {'allow': ['x']}
        assert 'already present' in hookserve.wire_token(root, home)


def test_the_service_answers_over_loopback_http(tmp_path: Path) -> None:
    """End to end: a real server on an ephemeral port, the tool's request shape, the engine's verdict."""
    from http.server import HTTPServer  # noqa: PLC0415

    service = hookserve.Service(hookserve.token(tmp_path), str(node_path()))
    stopped = threading.Event()
    server = HTTPServer(('127.0.0.1', 0), hookserve._handler(service, stopped))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        assert hookserve.health(port, tmp_path)
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/hook/PreToolUse/if-down/run/dev_lab.dev.hookserve/start',
            data=_shell(DENIED).encode(),
            headers={'Authorization': f'Bearer {service.secret}', 'Content-Type': 'application/json'},
        )
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 -- loopback
            assert response.status == 200
            assert _reason(response.read().decode())
    finally:
        server.shutdown()
        service.close()


def test_health_prints_one_line_when_up(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(hookserve, 'health', lambda *_a, **_k: True)
    assert hookserve.main(['health']) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    assert 'up' in out[0]


class TestStarting:
    def test_session_start_launches_detached_and_never_waits(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ) -> None:
        launched: list[int] = []
        monkeypatch.setattr(hookserve, 'health', lambda *_a, **_k: False)
        monkeypatch.setattr(hookserve, '_launch', lambda port, _root: launched.append(port))
        monkeypatch.setattr(hookserve, 'wire_token', lambda *_a, **_k: 'hook service token already present: x')
        monkeypatch.setattr('sys.stdin', __import__('io').StringIO(json.dumps({'cwd': str(tmp_path)})))
        began = __import__('time').monotonic()
        assert hookserve.main(['session-start', '--port', '1']) == 0
        assert __import__('time').monotonic() - began < 0.5
        assert launched == [1]
        assert 'starting' in json.loads(capsys.readouterr().out)['systemMessage']

    def test_start_names_nothing_listening_rather_than_a_bare_not_up(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(hookserve, 'health', lambda *_a, **_k: False)
        monkeypatch.setattr(hookserve, '_launch', lambda *_a: None)
        monkeypatch.setattr(hookserve, '_START_WAIT_S', 0.2)
        monkeypatch.setattr(hookserve, '_listening', lambda _port: False)
        up, said = hookserve.start(1)
        assert not up
        assert 'nothing listens' in said

    def test_start_names_a_port_held_by_another(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(hookserve, 'health', lambda *_a, **_k: False)
        monkeypatch.setattr(hookserve, '_launch', lambda *_a: None)
        monkeypatch.setattr(hookserve, '_START_WAIT_S', 0.2)
        monkeypatch.setattr(hookserve, '_listening', lambda _port: True)
        assert 'another process holds' in hookserve.start(1)[1]

    def test_the_client_verbs_import_no_http_machinery(self) -> None:
        import subprocess  # noqa: PLC0415
        import sys  # noqa: PLC0415

        heavy = '("http.client", "http.server", "email")'
        probe = f'import sys, dev_lab.dev.hookserve; print(sorted(m for m in {heavy} if m in sys.modules))'
        out = subprocess.run([sys.executable, '-c', probe], capture_output=True, text=True, check=True).stdout
        assert out.strip() == '[]'


def test_warm_loads_every_declared_row_module_before_the_first_call() -> None:
    import sys  # noqa: PLC0415

    from dev_lab.dev.agent_wiring import declared  # noqa: PLC0415

    one = hookserve.Service(SECRET)
    try:
        one.warm(REPO)
        assert all(wire.module in sys.modules for wire in declared(REPO))
    finally:
        one.close()


def test_the_engines_python_questions_are_answered_in_process(
    service: hookserve.Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live-run row asks ``dev_lab.dev.liverun``: the resident service answers it, starting no interpreter."""
    asked: list[str] = []
    real = service._ask
    monkeypatch.setattr(service, '_ask', lambda spec: asked.append(spec['module']) or real(spec))
    payload = json.loads(_shell(DENIED))
    del payload['dev_lab_live_run_absent']
    assert _reason(service.answer('PreToolUse', json.dumps(payload), f'Bearer {SECRET}'))
    assert 'dev_lab.dev.liverun' in asked

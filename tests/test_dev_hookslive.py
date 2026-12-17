"""HOOKS-LIVE-OR-LOUD: a session whose hooks do not run says so at its start, by name and door.

Every arm plants a checkout in a temp dir (a ``.git`` dir, the launcher, the settings) and fakes the two slow
facts -- the deny engine's canary and the agent-guard inspection -- so each cause is shown saying no as well as yes.
The engine arms drive the shipped engine, never a model of it.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev import agent_wiring, agentsection, hookslive
from dev_lab.dev.agenthooks import engine_path
from dev_lab.dev.jsrun import node_path

SESSION = 'a1b2c3d4-0000-4000-8000-000000000001'
LAUNCHER = Path(hookslive.__file__).with_name('agent_launcher.cjs')
#: dev-lab's own rendered rules: the family's refusing rows.
FAMILY_RULES = Path(__file__).resolve().parents[1] / '.claude' / 'hooks' / 'deny-rules.json'


def _checkout(root: Path) -> Path:
    (root / '.git').mkdir(parents=True)
    hooks = root / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    (hooks / 'py.cjs').write_text('// launcher\n', encoding='utf-8')
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _checkout(tmp_path / 'repo')


def _live_guard(_root: Path) -> list[hookslive.Cause]:
    return []


def _beat_of(repo: Path) -> Path:
    beat = hookslive.heartbeat(repo, SESSION)
    assert beat is not None
    return beat


def _refused(_root: Path) -> str:
    return ''


def _state(
    repo: Path,
    *,
    dev: dict[str, str] | None = None,
    guard: hookslive.Guard = _live_guard,
    user_settings: Path | None = None,
) -> hookslive.State:
    return hookslive.diagnose(repo, dev=dev or {}, user_settings=user_settings, guard=guard)


def _run(monkeypatch: pytest.MonkeyPatch, repo: Path, verb: str, *, state: hookslive.State | None = None) -> dict:
    monkeypatch.setattr(hookslive, '_root', lambda _payload: repo)
    monkeypatch.setattr(hookslive, '_diagnosed', lambda _root: state or _state(repo))
    monkeypatch.setattr(hookslive, '_canary', _refused)
    payload = {'session_id': SESSION, 'cwd': str(repo), 'hook_event_name': verb}
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(payload)))
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', out)
    assert hookslive.main([verb]) == 0, 'a hook verb always exits 0: its answer is its JSON'
    return json.loads(out.getvalue()) if out.getvalue().strip() else {}


# --- the static causes -----------------------------------------------------------------------------------------


def test_a_clean_checkout_has_no_cause(repo: Path) -> None:
    assert _state(repo).causes == ()


def test_a_quarantined_launcher_is_named_with_its_restore_door(repo: Path) -> None:
    (repo / '.claude' / 'hooks' / 'py.cjs').unlink()
    (cause,) = _state(repo).causes
    assert cause.name == 'LAUNCHER-ABSENT'
    assert 'git -C' in cause.door
    assert 'restore -- .claude/hooks/py.cjs' in cause.door


def _wired(repo: Path, transport: str = 'command') -> None:
    hooks = repo / '.claude' / 'hooks'
    (hooks / 'deny-commands.cjs').write_text('// engine', encoding='utf-8')
    (hooks / 'deny-rules.json').write_text('[]', encoding='utf-8')
    wired: dict[str, list[dict[str, object]]] = {}
    for row in agent_wiring.rows(repo, transport):
        hook = {'type': 'http', 'url': row.url} if row.url else {'type': 'command', 'command': row.command}
        wired.setdefault(row.event, []).append({'hooks': [hook]})
    (repo / '.claude' / 'settings.json').write_text(json.dumps({'hooks': wired}), encoding='utf-8')


def test_rendered_wiring_has_no_cause(repo: Path) -> None:
    _wired(repo)
    assert hookslive.wiring_causes(repo) == []


def test_http_transport_wiring_has_no_cause(repo: Path) -> None:
    _wired(repo, 'http')
    assert hookslive.wiring_causes(repo) == []


def test_an_http_wiring_missing_a_row_is_stale(repo: Path) -> None:
    _wired(repo, 'http')
    settings = repo / '.claude' / 'settings.json'
    document = json.loads(settings.read_text(encoding='utf-8'))
    del document['hooks']['Stop']
    settings.write_text(json.dumps(document), encoding='utf-8')
    (cause,) = hookslive.wiring_causes(repo)
    assert cause.name == 'WIRING-STALE'
    assert 'Stop' in cause.said


def test_a_settings_file_missing_the_session_start_row_names_the_install_door(repo: Path) -> None:
    _wired(repo)
    settings = repo / '.claude' / 'settings.json'
    document = json.loads(settings.read_text(encoding='utf-8'))
    del document['hooks']['SessionStart']
    settings.write_text(json.dumps(document), encoding='utf-8')
    (cause,) = hookslive.wiring_causes(repo)
    assert cause.name == 'WIRING-STALE'
    assert 'SessionStart' in cause.said
    assert '-m dev_lab.dev.agent_guard --install --repo' in cause.door


def test_an_absent_engine_and_settings_are_named(repo: Path) -> None:
    names = [cause.name for cause in hookslive.wiring_causes(repo)]
    assert names == ['AGENT-GUARD-ABSENT', 'AGENT-GUARD-ABSENT', 'WIRING-ABSENT']


def test_a_hand_disable_is_a_cause_naming_the_file_and_the_marker_after_the_users_ok(repo: Path) -> None:
    local = repo / '.claude' / 'settings.local.json'
    local.write_text('{"disableAllHooks": true}', encoding='utf-8')
    marker = repo / '.claude' / 'hooks-disabled-2026-12-02.txt'
    marker.write_text('Temporary (Sophos incident)', encoding='utf-8')
    (cause,) = _state(repo).causes
    assert cause.name == 'HOOKS-DISABLED'
    assert str(local) in cause.said
    assert marker.name in cause.said
    assert "user's OK" in cause.door
    assert '[dev] hooks = "disabled"' in cause.door, 'the other door: declare the disable on the machine'


def test_a_user_level_disable_is_found_too(repo: Path, tmp_path: Path) -> None:
    user = tmp_path / 'user-settings.json'
    user.write_text('{"disableAllHooks": true}', encoding='utf-8')
    (cause,) = _state(repo, user_settings=user).causes
    assert str(user) in cause.said


def test_disable_all_hooks_false_is_not_a_cause(repo: Path) -> None:
    (repo / '.claude' / 'settings.local.json').write_text('{"disableAllHooks": false}', encoding='utf-8')
    assert _state(repo).causes == ()


def test_a_declared_disable_is_reported_never_a_cause(repo: Path) -> None:
    """User ruling D500: a machine may declare its hooks off; that is reported, never failed."""
    (repo / '.claude' / 'settings.local.json').write_text('{"disableAllHooks": true}', encoding='utf-8')
    state = _state(repo, dev={'hooks': 'disabled', 'hooks_ruling': 'D500'})
    assert state.causes == ()
    assert state.ruling == 'D500'
    report = hookslive.report(state)
    assert 'DISABLED on this machine by declaration' in report
    assert 'D500' in report
    assert 'not enforced here' in report
    assert 'codeplace' in report, 'the guards the disable switches off are named'


def test_a_disable_declared_without_its_ruling_is_a_cause(repo: Path) -> None:
    (cause,) = _state(repo, dev={'hooks': 'disabled'}).causes
    assert cause.name == 'HOOKS-DISABLED'
    assert 'hooks_ruling' in cause.door


# --- SessionStart: the heartbeat and the banner ------------------------------------------------------------------


def test_session_start_writes_the_heartbeat_and_says_live(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    said = _run(monkeypatch, repo, 'session-start')
    banner = said['systemMessage']
    assert banner.startswith('[hooks] LIVE')
    assert said['hookSpecificOutput']['additionalContext'] == banner, 'the agent reads the same banner'
    assert f'`{hookslive.CANARY}`' in banner, 'the canary it proved is named'
    assert _beat_of(repo).is_file()


def test_session_start_names_each_cause_and_its_door(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    (repo / '.claude' / 'hooks' / 'py.cjs').unlink()
    said = _run(monkeypatch, repo, 'session-start')
    assert said['systemMessage'].startswith('[hooks] NOT LIVE')
    assert 'LAUNCHER-ABSENT' in said['systemMessage']
    assert 'restore -- .claude/hooks/py.cjs' in said['systemMessage']


def test_a_canary_the_engine_lets_through_is_a_cause(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    monkeypatch.setattr(hookslive, '_root', lambda _payload: repo)
    monkeypatch.setattr(hookslive, '_diagnosed', lambda _root: _state(repo))
    monkeypatch.setattr(hookslive, '_canary', lambda _root: 'the deny engine let the planted canary through')
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps({'session_id': SESSION, 'cwd': str(repo)})))
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', out)
    hookslive.main(['session-start'])
    banner = json.loads(out.getvalue())['systemMessage']
    assert banner.startswith('[hooks] NOT LIVE')
    assert 'DENY-CANARY' in banner


def _shipped(tmp_path: Path) -> Path:
    root = _checkout(tmp_path / 'repo')
    (root / '.claude' / 'hooks' / 'deny-commands.cjs').write_bytes(engine_path('deny-commands').read_bytes())
    (root / '.claude' / 'hooks' / 'deny-rules.json').write_bytes(FAMILY_RULES.read_bytes())
    return root


def test_the_canary_is_refused_by_the_shipped_engine_and_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The planted denial is real: the shipped engine refuses it under the family's rendered rules.

    The bound is lifted so a slow runner cannot turn the verdict into ``unproven`` (that branch has its own test).
    """
    monkeypatch.setattr(hookslive, 'CANARY_BOUND_S', 120.0)
    root = _shipped(tmp_path)
    assert hookslive._canary(root) == ''
    (root / '.claude' / 'hooks' / 'deny-rules.json').write_text('[]', encoding='utf-8')
    assert 'let the planted' in hookslive._canary(root)


def test_an_engine_past_the_bound_is_unproven(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The production bound reaches the engine run as its timeout, and a timeout says unproven, never a cause."""
    asked: list[float] = []

    def slow(*_args: object, timeout: float, **_kwargs: object) -> None:
        asked.append(timeout)
        raise subprocess.TimeoutExpired(cmd=['node'], timeout=timeout)

    monkeypatch.setattr(hookslive.shutil, 'which', lambda _name: 'node')
    monkeypatch.setattr(hookslive._door, 'run', slow)
    said = hookslive._canary(tmp_path)
    assert asked == [hookslive.CANARY_BOUND_S] == [2.5]
    assert said.startswith('unproven: the deny engine took over 2.5 s')


def test_a_slow_canary_is_unproven_never_a_cause(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    monkeypatch.setattr(hookslive, '_root', lambda _payload: repo)
    monkeypatch.setattr(hookslive, '_diagnosed', lambda _root: _state(repo))
    monkeypatch.setattr(hookslive, '_canary', lambda _root: 'unproven: the deny engine took over 2.5 s')
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps({'session_id': SESSION, 'cwd': str(repo)})))
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', out)
    hookslive.main(['session-start'])
    banner = json.loads(out.getvalue())['systemMessage']
    assert banner.startswith('[hooks] LIVE')
    assert 'unproven' in banner


# --- UserPromptSubmit: block once, never brick ---------------------------------------------------------------------


def test_no_heartbeat_blocks_the_first_prompt_once(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    first = _run(monkeypatch, repo, 'prompt')
    assert first['decision'] == 'block'
    assert 'SESSIONSTART-DID-NOT-RUN' in first['reason']
    assert 'blocked ONCE' in first['reason']
    second = _run(monkeypatch, repo, 'prompt')
    assert second.get('decision') != 'block', 'a session whose SessionStart cannot run is told, never bricked'


def test_a_clean_heartbeat_is_silent(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    _run(monkeypatch, repo, 'session-start')
    assert _run(monkeypatch, repo, 'prompt') == {}


def test_causes_named_at_start_stay_in_context_until_fixed(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    launcher = repo / '.claude' / 'hooks' / 'py.cjs'
    launcher.unlink()
    _run(monkeypatch, repo, 'session-start')
    still = _run(monkeypatch, repo, 'prompt')
    assert still.get('decision') != 'block'
    assert 'LAUNCHER-ABSENT' in still['hookSpecificOutput']['additionalContext']
    assert 'NOT LIVE' in still['systemMessage']
    launcher.write_text('// restored\n', encoding='utf-8')
    fixed = _run(monkeypatch, repo, 'prompt')
    assert fixed['systemMessage'].startswith('[hooks] LIVE now')
    assert _run(monkeypatch, repo, 'prompt') == {}


def test_a_declared_disable_never_blocks(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    (repo / '.claude' / 'settings.local.json').write_text('{"disableAllHooks": true}', encoding='utf-8')
    state = _state(repo, dev={'hooks': 'disabled', 'hooks_ruling': 'D500'})
    said = _run(monkeypatch, repo, 'prompt', state=state)
    assert said.get('decision') != 'block'
    assert 'D500' in said['systemMessage']


# --- the check door ----------------------------------------------------------------------------------------------


def test_check_exits_one_naming_a_cause_and_zero_on_a_declared_disable(
    monkeypatch: pytest.MonkeyPatch, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / '.claude' / 'settings.local.json').write_text('{"disableAllHooks": true}', encoding='utf-8')
    monkeypatch.setattr(hookslive, '_diagnosed', lambda _root: _state(repo))
    assert hookslive.main(['check', '--repo', str(repo), '--session', '']) == 1
    assert 'HOOKS-DISABLED' in capsys.readouterr().out
    declared = _state(repo, dev={'hooks': 'disabled', 'hooks_ruling': 'D500'})
    monkeypatch.setattr(hookslive, '_diagnosed', lambda _root: declared)
    assert hookslive.main(['check', '--repo', str(repo), '--session', '']) == 0
    assert 'D500' in capsys.readouterr().out


def test_check_names_a_session_whose_start_never_ran(
    monkeypatch: pytest.MonkeyPatch, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hookslive, '_diagnosed', lambda _root: _state(repo))
    assert hookslive.main(['check', '--repo', str(repo), '--session', SESSION]) == 1
    assert 'SESSIONSTART-DID-NOT-RUN' in capsys.readouterr().out


# --- the wiring and the agent instructions -------------------------------------------------------------------------


def test_the_rows_are_wired_inline_as_guards() -> None:
    rows = {(wire.events, wire.argv): wire for wire in agent_wiring.WIRING if wire.module == 'dev_lab.dev.hookslive'}
    start, prompt = rows[('SessionStart',), ('session-start',)], rows[('UserPromptSubmit',), ('prompt',)]
    assert (start.may_block, start.detached, start.once) == (True, False, False), 'the banner is in the first context'
    assert (prompt.may_block, prompt.detached) == (True, False)


def test_the_family_section_says_a_missing_banner_means_dead_hooks() -> None:
    section = agentsection.render_section()
    assert '`HOOKS-LIVE-OR-LOUD`' in section
    assert 'banner' in section


# --- the engine: the one hook that survives a dead launcher ---------------------------------------------------------


def _engine(root: Path, payload: dict, rules: str = '[]') -> dict:
    hooks = root / '.claude' / 'hooks'
    (hooks / 'deny-commands.cjs').write_bytes(engine_path('deny-commands').read_bytes())
    (hooks / 'deny-rules.json').write_text(rules, encoding='utf-8')
    (hooks / 'venv_resolver.cjs').write_bytes(LAUNCHER.with_name('venv_resolver.cjs').read_bytes())
    done = subprocess.run(
        [str(node_path()), str(hooks / 'deny-commands.cjs'), str(hooks / 'deny-rules.json')],
        input=json.dumps(payload), capture_output=True, text=True, encoding='utf-8', check=False, cwd=root,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout) if done.stdout.strip() else {}


def _shell(root: Path) -> dict:
    return {'session_id': SESSION, 'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': str(root)}


def test_the_engine_says_once_when_no_heartbeat_names_this_session(repo: Path) -> None:
    (repo / '.claude' / 'hooks' / 'py.cjs').unlink()
    said = _engine(repo, _shell(repo))
    assert 'NOT LIVE' in said['systemMessage']
    assert 'SessionStart' in said['hookSpecificOutput']['additionalContext']
    assert 'restore -- .claude/hooks/py.cjs' in said['systemMessage'], 'the quarantined launcher is named'
    assert _engine(repo, _shell(repo)) == {}, 'said once per session'


def test_a_refused_call_keeps_its_reason_and_the_next_allowed_call_tells_the_agent(repo: Path) -> None:
    rules = json.dumps([{'name': 'PLANTED', 'pattern': 'ls', 'reason': 'PLANTED: refused.'}])
    refused = _engine(repo, _shell(repo), rules)
    assert refused['hookSpecificOutput']['permissionDecisionReason'] == 'PLANTED: refused.'
    assert 'NOT LIVE' in refused['systemMessage'], 'the user is told at once'
    allowed = _engine(repo, {**_shell(repo), 'tool_input': {'command': 'pwd'}}, rules)
    assert 'NOT LIVE' in allowed['hookSpecificOutput']['additionalContext'], 'the agent is told on the first pass'


def test_the_engine_is_silent_when_the_heartbeat_stands(repo: Path) -> None:
    beat = _beat_of(repo)
    beat.parent.mkdir(parents=True)
    beat.write_text('{}', encoding='utf-8')
    assert _engine(repo, _shell(repo)) == {}


def test_a_probe_without_a_session_is_never_told(repo: Path) -> None:
    payload = _shell(repo)
    del payload['session_id']
    assert _engine(repo, payload) == {}


# --- the launcher: a start it cannot run answers in JSON ----------------------------------------------------------


@pytest.mark.parametrize('event', ['SessionStart', 'UserPromptSubmit'])
def test_a_launcher_with_no_interpreter_is_loud_at_start_and_prompt(tmp_path: Path, event: str) -> None:
    (tmp_path / '.venv').mkdir()
    env = {**os.environ, 'CLAUDE_PROJECT_DIR': str(tmp_path)}
    done = subprocess.run(
        [str(node_path()), str(LAUNCHER), '-m', 'dev_lab.dev.hookdispatch', event],
        capture_output=True, text=True, encoding='utf-8', env=env, cwd=tmp_path, check=False,
    )  # fmt: skip
    assert done.returncode == 0, 'never a block: the hooks cannot run, so they cannot be fixed from a prompt'
    said = json.loads(done.stdout)
    assert said['systemMessage'].startswith('[hooks] NOT LIVE')
    assert 'VENV-HAS-ITS-INTERPRETER' in said['systemMessage']
    assert said['hookSpecificOutput'] == {'hookEventName': event, 'additionalContext': said['systemMessage']}


def test_a_launcher_with_no_interpreter_stays_quiet_on_stdout_elsewhere(tmp_path: Path) -> None:
    (tmp_path / '.venv').mkdir()
    env = {**os.environ, 'CLAUDE_PROJECT_DIR': str(tmp_path)}
    done = subprocess.run(
        [str(node_path()), str(LAUNCHER), '-m', 'dev_lab.dev.hookdispatch', 'Stop'],
        capture_output=True, text=True, encoding='utf-8', env=env, cwd=tmp_path, check=False,
    )  # fmt: skip
    assert done.stdout == ''
    assert 'VENV-HAS-ITS-INTERPRETER' in done.stderr

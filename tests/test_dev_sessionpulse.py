"""SEAT-LANE-CENSUS, the session half: each session's busy/idle clock and its running subagents, from its hooks.

v1 #1 (comment 57524): nothing reported a session's live subagent count or whether it sat idle at a prompt. The
harness hooks now record it under the machine home; each test plants the case its reader must say no to.
"""

from __future__ import annotations

import io
import json

from dev_lab.dev import agent_wiring, sessionpulse

NATIVE = 'abc-123'
CLAUDE_ENV = {'CLAUDE_CODE_SESSION_ID': NATIVE}


def _hook(verb: str, payload: dict[str, object], env: dict[str, str] | None = None) -> int:
    return sessionpulse.main([verb], stdin=io.StringIO(json.dumps(payload)), env=CLAUDE_ENV if env is None else env)


def test_a_prompt_makes_the_session_busy_and_its_stop_idle() -> None:
    assert _hook('start', {'session_id': NATIVE, 'cwd': '/w/a'}) == 0
    assert _hook('prompt', {'session_id': NATIVE}) == 0
    busy = sessionpulse.read(NATIVE)
    assert busy.identity == f'claude:{NATIVE}'
    assert busy.cwd == '/w/a'
    assert busy.state == 'busy', 'a prompt with no stop after it is a turn in progress'
    _hook('stop', {'session_id': NATIVE})
    idle = sessionpulse.read(NATIVE)
    assert idle.state == 'idle'
    assert idle.idle_since == idle.stop


def test_subagents_are_counted_from_start_to_stop() -> None:
    _hook('start', {'session_id': NATIVE})
    for agent in ('a1', 'a2', 'a3'):
        _hook('agent-start', {'session_id': NATIVE, 'agent_id': agent, 'agent_type': 'general-purpose'})
    _hook('agent-stop', {'session_id': NATIVE, 'agent_id': 'a2'})
    assert sessionpulse.read(NATIVE).subagents == 2
    _hook('agent-stop', {'session_id': NATIVE})  # a stop naming no agent (agy's synthetic one) removes nothing
    assert sessionpulse.read(NATIVE).subagents == 2


def test_a_session_end_is_recorded_and_clears_its_agents() -> None:
    _hook('start', {'session_id': NATIVE})
    _hook('agent-start', {'session_id': NATIVE, 'agent_id': 'a1'})
    _hook('end', {'session_id': NATIVE})
    ended = sessionpulse.read(NATIVE)
    assert ended.state == 'ended'
    assert ended.subagents == 0


def test_a_harness_without_subagent_events_says_unsupported_by_name() -> None:
    codex = {'CODEX_THREAD_ID': 'cx-1'}
    _hook('prompt', {'session_id': 'cx-1'}, codex)
    pulse = sessionpulse.read('cx-1')
    assert pulse.subagents is None
    assert 'codex' in sessionpulse.unsupported(pulse.identity), 'the cause names the harness'
    assert sessionpulse.unsupported(f'claude:{NATIVE}') == ''


def test_every_session_with_a_pulse_is_listed_and_an_invalid_id_is_not() -> None:
    _hook('start', {'session_id': NATIVE})
    assert _hook('start', {'session_id': '../escape'}, {}) == 0, 'a hook always exits 0'
    assert [p.native for p in sessionpulse.pulses()] == [NATIVE]


def test_the_hooks_are_wired_inline_on_every_event_they_read() -> None:
    wired = {(w.events, w.argv) for w in agent_wiring.WIRING if w.module == 'dev_lab.dev.sessionpulse'}
    assert {argv for _, argv in wired} == {(verb,) for verb in sessionpulse.EVENTS.values()}
    assert {events for events, _ in wired} == {(event,) for event in sessionpulse.EVENTS}
    rows = [w for w in agent_wiring.WIRING if w.module == 'dev_lab.dev.sessionpulse']
    assert not any(w.detached or w.may_block for w in rows), 'a cheap write, inline, never a guard'

"""D319 #3: an event reaches a session whose turn ended, as a prompt, whatever harness runs it.

One neutral delivery queue per session (its inbox); each harness reaches it through its adapter. Each test plants the
case its check must say no to.
"""

from __future__ import annotations

import io
import json

import pytest

from dev_lab.dev import _forgefeed_inbox, forgefeed, native_session, sessionwake


def test_an_idle_sessions_await_returns_the_event_as_a_prompt_and_consumes_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 2:
            _forgefeed_inbox.deliver('s1', 'forge#4 (pr) changed: review asked')

    clock = iter(float(n) for n in range(100))
    assert sessionwake.await_events('s1', timeout_s=60, poll_s=1, sleep=sleep, clock=lambda: next(clock)) == [
        'forge#4 (pr) changed: review asked'
    ]
    assert len(slept) == 2, 'returned on the poll after the event landed'
    payload = json.dumps({'session_id': 's1'})
    assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
    assert capsys.readouterr().out == '', 'consumed: the next prompt does not repeat it'


def test_an_await_with_nothing_ends_at_its_bound_naming_how_to_re_arm(capsys: pytest.CaptureFixture[str]) -> None:
    clock = iter(float(n) for n in range(0, 1000, 10))
    found = sessionwake.await_events('s2', timeout_s=30, poll_s=10, sleep=lambda _s: None, clock=lambda: next(clock))
    assert found == [], 'PLANTED CONTROL: nothing delivered, nothing said as news'
    _forgefeed_inbox.deliver('s2', 'forge#5 changed')
    assert forgefeed.main(['await', '--session', 's2', '--timeout', '1 s']) == 0
    said = capsys.readouterr().out
    assert sessionwake.RULE in said
    assert 'forge#5 changed' in said
    assert forgefeed.main(['await', '--session', 's2', '--timeout', '1 s']) == 0
    assert 'forgefeed await' in capsys.readouterr().out, 'a timeout names the re-arm door'


def test_every_declared_harness_has_a_wake_adapter_naming_its_surface() -> None:
    harnesses = {row['agent'] for row in native_session._catalog()['harnesses']}
    assert set(sessionwake.ADAPTERS) == harnesses
    for agent, adapter in sessionwake.ADAPTERS.items():
        assert adapter.surface, f'{agent}: names the harness surface that wakes an idle session'
        assert 'forgefeed' in adapter.arm('sess-1'), f'{agent}: its arm line reaches the one queue'
    with pytest.raises(KeyError):
        sessionwake.ADAPTERS['nobody']  # PLANTED CONTROL: an undeclared harness has no adapter


def test_the_session_start_hook_arms_the_wake_for_the_running_harness(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(forgefeed, 'ensure', lambda: False)
    monkeypatch.setenv('CODEX_THREAD_ID', 'thread-0001')
    assert forgefeed.main(['session-start'], stdin=io.StringIO('{}')) == 0
    said = capsys.readouterr().out
    assert 'forgefeed await --session thread-0001' in said
    assert sessionwake.ADAPTERS['codex'].surface in said

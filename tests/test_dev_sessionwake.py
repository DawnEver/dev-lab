"""D319 #3: an event reaches a session whose turn ended, as a prompt, whatever harness runs it.

One neutral delivery queue per session (its inbox); each harness reaches it through its adapter. Each test plants the
case its check must say no to.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.dev import (
    _forgefeed_hear,
    _forgefeed_inbox,
    _forgefeed_session,
    agenthooks,
    forgefeed,
    native_session,
    sessionwake,
    shelllife,
)
from dev_lab.dev._deny_background_row import SLEEP_POLL
from dev_lab.dev.forgeissue import IssueComment
from dev_lab.dev.hook_adoption import HookAdoption, render

if TYPE_CHECKING:
    from collections.abc import Callable


def test_an_idle_sessions_await_returns_the_event_as_a_prompt_and_consumes_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 2:
            _forgefeed_inbox.deliver('s1', 'forge#4 (pr) changed: review asked')

    clock = iter(float(n) for n in range(100))
    found = sessionwake.await_events('s1', timeout_s=60, poll_s=1, sleep=sleep, clock=lambda: next(clock))
    assert [event.line for event in found] == ['forge#4 (pr) changed: review asked']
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


_SID = '0b1c2d3e-0000-4000-8000-000000000001'


def _transcript(tmp_path: Path, met: tuple[bool, ...] = ()) -> str:
    """A Claude Code transcript whose goal_status attachments say *met* in order."""
    lines = [json.dumps({'type': 'user', 'message': {'content': 'hi'}})]
    lines += [json.dumps({'type': 'attachment', 'attachment': {'type': 'goal_status', 'met': m}}) for m in met]
    path = tmp_path / 't.jsonl'
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return str(path)


def _await_proc(session: str) -> dict[int, tuple[int, str]]:
    return {42: (1, f'python.exe -m dev_lab.dev.forgefeed await --session {session} --timeout 30m')}


def test_a_goal_session_with_no_await_is_told_the_exact_await_line(tmp_path: Path) -> None:
    payload = {'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False,))}
    reason = sessionwake.stop_check(payload, table=dict)
    assert reason is not None
    assert sessionwake.await_line(_SID) in reason
    assert sessionwake.stop_check(payload, table=lambda: _await_proc(_SID)) is None, 'armed: silent'
    other = _await_proc('0b1c2d3e-0000-4000-8000-000000000002')
    assert sessionwake.stop_check(payload, table=lambda: other) is not None, "another session's await does not count"


def test_no_goal_a_met_goal_or_a_second_stop_is_never_held(tmp_path: Path) -> None:
    none = {'session_id': _SID, 'transcript_path': _transcript(tmp_path)}
    assert sessionwake.stop_check(none, table=dict) is None, 'PLANTED CONTROL: no goal, never held'
    met = {'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False, True))}
    assert sessionwake.stop_check(met, table=dict) is None, 'the last goal_status rules'
    again = {'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False,)), 'stop_hook_active': True}
    assert sessionwake.stop_check(again, table=dict) is None
    assert sessionwake.stop_check({'session_id': _SID, 'transcript_path': str(tmp_path / 'gone')}, table=dict) is None


def _queued(tmp_path: Path, *contents: str, met: tuple[bool, ...] = ()) -> Path:
    """A transcript where each of *contents* was typed while a turn ran (queued), then *met* goal_status attachments."""
    lines = [json.dumps({'type': 'queue-operation', 'operation': 'enqueue', 'content': c}) for c in contents]
    lines += [json.dumps({'type': 'attachment', 'attachment': {'type': 'goal_status', 'met': m}}) for m in met]
    path = tmp_path / 'q.jsonl'
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


def test_a_goal_typed_mid_turn_is_still_a_goal(tmp_path: Path) -> None:
    """A /goal queued mid-turn is the user's goal.

    Measured v1 #705, 2026-12-07: a /goal typed or pasted while a turn ran was queued and delivered as text, never
    run, so no goal_status was written and the Stop hook let a seat idle.
    """
    assert sessionwake.goal_active(_queued(tmp_path, '<pasted_content id="f74b">\n/goal land the module'))
    assert sessionwake.goal_active(_queued(tmp_path, '/goal land the module'))
    assert not sessionwake.goal_active(_queued(tmp_path, 'see /goal in the docs')), 'PLANTED CONTROL: a mention'
    assert not sessionwake.goal_active(_queued(tmp_path, '/goal land it', '/goal clear')), 'a queued clear ends it'
    assert not sessionwake.goal_active(_queued(tmp_path, '/goal land it', met=(True,))), 'a later goal_status rules'


def test_the_stop_hook_blocks_with_the_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessionwake.proctable, 'process_table', dict)
    payload = json.dumps({'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False,))})
    assert sessionwake.main(['stop'], stdin=io.StringIO(payload)) == 0
    said = json.loads(capsys.readouterr().out)
    assert said['decision'] == 'block'
    assert sessionwake.await_line(_SID) in said['reason']


def test_await_prints_every_new_comment_on_a_changed_thread_and_moves_the_read_receipt(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #442: ``await`` said only "changed at"; the session had to read each thread by hand to learn what was said."""
    key = 'forge.example/o/r#5'
    thread = [
        IssueComment(5, 11, 'alice', 'first\nsecond\nthird\nfourth', '2026-11-30T10:00:00Z'),
        IssueComment(5, 12, 'bob', 'ok', '2026-11-30T10:05:00Z'),
    ]
    asked: list[str | None] = []

    def reader(named: str) -> Callable[[str | None], list[IssueComment]]:
        assert named == key

        def read(since: str | None) -> list[IssueComment]:
            asked.append(since)
            return [one for one in thread if since is None or one.created >= since]

        return read

    monkeypatch.setattr(_forgefeed_session, 'reader', reader)
    _forgefeed_inbox.deliver('s9', f'{key} (issue) changed at 2026-11-30T10:05:00Z: t', thread=key)
    _forgefeed_inbox.deliver('s9', 'forge#4 (pr) status: green')  # PLANTED CONTROL: no thread, no comment read
    assert forgefeed.main(['await', '--session', 's9', '--timeout', '1 s']) == 0
    out = capsys.readouterr().out
    assert out.index('changed at') < out.index('alice 2026-11-30T10:00:00Z') < out.index('third') < out.index('bob')
    assert 'fourth' not in out, 'the first lines of each comment, not its whole body'
    assert asked == [None]
    thread.append(IssueComment(5, 13, 'carol', 'new', '2026-11-30T11:00:00Z'))
    _forgefeed_inbox.deliver('s9', f'{key} (issue) changed at 2026-11-30T11:00:00Z: t', thread=key)
    assert forgefeed.main(['await', '--session', 's9', '--timeout', '1 s']) == 0
    out = capsys.readouterr().out
    assert 'carol' in out
    assert 'alice' not in out, 'the receipt moved: a comment read once is not shown again'
    assert 'bob' not in out, 'PLANTED CONTROL: the comment AT the receipt time is not shown twice'
    assert asked[1] == '2026-11-30T10:05:00Z', 'the next await reads from the receipt'


def test_any_live_await_for_the_session_counts_whoever_launched_it(tmp_path: Path) -> None:
    payload = {'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False,))}
    launched = [
        rf'"C:\py\python.exe" -m dev_lab.dev.forgefeed await --session {_SID} --follow',
        f'/usr/bin/bash -c "python -m dev_lab.dev.forgefeed await --follow --session {_SID}"',
        f'powershell.exe -Command "python -m dev_lab.dev.forgefeed await --session \'{_SID}\'"',
        f'python -m dev_lab.dev.forgefeed await --session={_SID}',
    ]
    for cmd in launched:
        assert sessionwake.stop_check(payload, table=lambda c=cmd: {9: (1, c)}) is None, cmd
    stranger = f'python -m dev_lab.dev.forgefeed status {_SID}'
    assert sessionwake.stop_check(payload, table=lambda: {9: (1, stranger)}) is not None, 'not an await'
    reason = sessionwake.stop_check(payload, table=dict) or ''
    monitor, _, shell = reason.partition(' ; or as a background command')
    assert '--follow' in monitor, 'the hold names the one long-lived wake'
    assert sessionwake.bounded_await_line(_SID) in shell, 'a shell that follows wakes nobody before it ends'


def test_await_follow_streams_each_event_as_one_line_and_never_exits(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ticks: list[float] = []

    def sleep(seconds: float) -> None:
        ticks.append(seconds)
        if len(ticks) == 1:
            _forgefeed_inbox.deliver('s9', 'forge#1 (pr) changed: a')
            _forgefeed_inbox.deliver('s9', 'forge#2 (issue) changed: b')
        if len(ticks) == 3:
            _forgefeed_inbox.deliver('s9', 'forge#3 (pr) changed: c')
        if len(ticks) == 5:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        sessionwake.follow('s9', poll_s=1, sleep=sleep)
    lines = capsys.readouterr().out.splitlines()
    assert lines == ['forge#1 (pr) changed: a', 'forge#2 (issue) changed: b', 'forge#3 (pr) changed: c']


def test_the_wake_door_the_stop_hook_prints_passes_every_guard(tmp_path: Path) -> None:
    """#1903: the printed door said bare ``python`` and ``timeout 25m``, both refused; each form must run as printed."""
    rules = tmp_path / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='suite', remedies={})), encoding='utf-8')
    doors = (sessionwake.bounded_await_line(_SID, follow=True), sessionwake.bounded_await_line(_SID))
    payload = {'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False,))}
    reason = sessionwake.stop_check(payload, table=dict)
    assert reason is not None
    for door in doors:
        assert door in reason, door
        assert agenthooks.decide(door, rules) is None, door
        assert not re.match(r'python(?:\.exe)?\s', door), f'a bare interpreter is refused: {door}'
        assert 'timeout 25m' not in door, door
        assert shelllife.admission(door, 0.0) is None, f'BACKGROUND-SHELL-IS-BOUNDED admits it: {door}'
    polling = cast('tuple[str, ...]', SLEEP_POLL['refuses'])[0]
    assert agenthooks.decide(polling, rules), 'PLANTED CONTROL: the engine refuses'


def test_a_delivered_batch_is_never_replayed_after_the_await_is_killed_and_restarted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _forgefeed_inbox.deliver('s7', 'forge#5 (pr) merged')
    _forgefeed_inbox.deliver('s7', 'forge#6 (issue) closed')

    def killed(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt  # the harness's timeout kills the await mid-print

    monkeypatch.setattr(sessionwake, 'emit', killed)
    with pytest.raises(KeyboardInterrupt):
        sessionwake.cli(['--session', 's7', '--timeout', '1 s'])
    monkeypatch.undo()
    capsys.readouterr()
    stale = _forgefeed_inbox._complete(_forgefeed_inbox._inbox('s7'))[:1]
    assert _forgefeed_inbox._advance(_forgefeed_inbox._cursor('s7'), stale) == [], 'a slower take cannot rewind it'
    assert sessionwake.await_events('s7', timeout_s=0, sleep=lambda _s: None) == [], 'the restarted await replays none'

    def stop(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        sessionwake.follow('s7', poll_s=1, sleep=stop)
    assert capsys.readouterr().out == '', 'nor does a restarted --follow'
    _forgefeed_inbox.deliver('s7', 'forge#7 (pr) opened')
    assert [e.line for e in sessionwake.await_events('s7', timeout_s=0)] == ['forge#7 (pr) opened']


def test_await_follow_flushes_each_line_so_a_piped_follower_hears_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """v1 #705: --follow into a pipe printed nothing for 50 min -- block-buffered lines never left the process."""

    class Pipe(io.StringIO):
        flushed: str = ''

        def flush(self) -> None:
            self.flushed = self.getvalue()

    pipe = Pipe()
    monkeypatch.setattr('sys.stdout', pipe)
    _forgefeed_inbox.deliver('s8', 'forge#1 (pr) changed: a')

    def sleep(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        sessionwake.follow('s8', sleep=sleep)
    assert 'forge#1 (pr) changed: a' in pipe.flushed, 'the line is flushed before the follower sleeps'


def test_a_bounded_follow_ends_cleanly_at_its_bound_naming_the_line_that_continues_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """TASK-HEARS-ITS-FORGE-EVENTS vs BACKGROUND-SHELL-IS-BOUNDED: a follow must live within a bound and say so."""
    clock = iter(float(n) for n in range(1000))
    _forgefeed_inbox.deliver('s11', 'forge#4 (pr) changed: d')
    sessionwake.follow('s11', poll_s=1, sleep=lambda _s: None, bound_s=3, clock=lambda: next(clock))
    assert capsys.readouterr().out.splitlines() == ['forge#4 (pr) changed: d'], 'streams, then returns at its bound'
    assert forgefeed.main(['await', '--session', _SID, '--follow', '--timeout', '0.01 s']) == 0
    said = capsys.readouterr().out
    assert 're-arm' in said
    assert sessionwake.bounded_await_line(_SID, follow=True) in said, 'the expiry names the exact line to continue'


def test_the_hold_says_re_arm_after_each_expiry_and_stays_quiet_while_a_bounded_wake_runs(tmp_path: Path) -> None:
    payload = {'session_id': _SID, 'transcript_path': _transcript(tmp_path, (False,))}
    reason = sessionwake.stop_check(payload, table=dict) or ''
    assert 're-arm it after each expiry' in reason, reason
    for door in (sessionwake.bounded_await_line(_SID, follow=True), sessionwake.bounded_await_line(_SID)):
        cmd = door.replace('timeout 30m ', '', 1)
        assert sessionwake.stop_check(payload, table=lambda c=cmd: {9: (1, c)}) is None, door


def test_a_server_mail_event_is_said_and_no_forge_thread_is_read_behind_it() -> None:
    """Measured 2026-12-22: the first server mail ended an await with ``ValueError``: its key ``mail`` holds no ``#``.

    PLANTED CONTROL: a forge thread beside it is still read by its key.
    """
    letter = _forgefeed_inbox.Event('mail 7 from S2-1: rebase please', _forgefeed_hear.SERVER_THREAD)
    assert sessionwake._said('s1', [letter], _forgefeed_session.unread) == [letter.line]
    asked: list[str] = []
    pull = _forgefeed_inbox.Event('changed', 'forge.example.org/o/r#5')
    sessionwake._said('s1', [letter, pull], lambda _session, key: asked.append(key) or [])
    assert asked == ['mail', 'forge.example.org/o/r#5']

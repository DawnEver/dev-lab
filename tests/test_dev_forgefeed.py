"""TASK-HEARS-ITS-FORGE-EVENTS through ONE machine hearer (dev-lab#581, D79).

A harness ``Monitor`` dies after 30 minutes, so a session waiting on a long PR was refused at every stop. One
watcher per machine polls every session's PRs, appends each change to the session's inbox and beats; a session is
heard while the beat is fresh and covers its open PRs. Each test plants its control.
"""

from __future__ import annotations

import functools
import io
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_state import FORGE, StateForge
from _task_ledger import on_branch, open_task, plant_ledger
from lab_commons.liveness import creation_stamp

from dev_lab.dev import (
    _forgefeed_hear,
    _forgefeed_inbox,
    _forgefeed_mail,
    forgefeed,
    forgefeedstatus,
    forgethreads,
    sessionfeed,
    sessionpoll,
    sessionprs,
)
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.forgework import Client, PullRequest
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

SHA = 'a' * 40


@pytest.fixture(autouse=True)
def _no_declared_repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PR-status tests hear no repository listing: the machine file's ``[repos]`` is never this box's."""
    monkeypatch.setattr(forgefeed, '_forges', list)


def _open(forge: StateForge, session: str = 's1', branch: str = 'pr/x') -> str:
    number = forge.add_pull(branch, 'main', sha=SHA)
    assert sessionprs.record_pr(session, FORGE, number, branch=branch, sha=SHA)
    return f'{FORGE.identity}#{number}'


def test_one_poll_delivers_each_change_to_its_own_sessions_inbox_once() -> None:
    forge = StateForge()
    key = _open(forge, 's1')
    other = _open(forge, 's2', 'pr/y')
    status_post(forge, SHA, context='tests/base', state='failure', description='boom')
    forgefeed.poll_once(clients=lambda _f: forge, now=100.0)
    forgefeed.poll_once(clients=lambda _f: forge, now=200.0)
    mine = _forgefeed_inbox.take_unread('s1')
    assert len(mine) == 1
    assert mine[0].startswith(key)
    assert 'failure' in mine[0]
    assert other not in ''.join(mine), "PLANTED CONTROL: another session's PR never reaches this inbox"
    assert _forgefeed_inbox.take_unread('s1') == [], 'a read event is not surfaced again'


def test_the_beat_hears_a_session_only_while_fresh_live_and_covering(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    _open(forge)
    assert not forgefeed.heard('s1', now=0.0), 'PLANTED CONTROL: no beat, nothing heard'
    with forgefeed.held() as mine:
        assert mine
        forgefeed.poll_once(clients=lambda _f: forge, now=1000.0)
        assert forgefeed.heard('s1', now=1000.0 + forgefeed.FRESH_S - 1)
        assert not forgefeed.heard('s1', now=1000.0 + forgefeed.FRESH_S + 1), 'PLANTED CONTROL: a stale beat'
        _open(forge, 's1', 'pr/later')
        assert not forgefeed.heard('s1', now=1001.0), 'PLANTED CONTROL: a PR the last poll did not cover'
        forgefeed.poll_once(clients=lambda _f: forge, now=1002.0)
        assert forgefeed.heard('s1', now=1003.0)
    monkeypatch.setattr(forgefeedstatus, 'still_the_same_process', lambda _pid, _created: False)
    assert not forgefeed.heard('s1', now=1003.0), 'PLANTED CONTROL: a dead watcher does not hear'


def test_the_watcher_is_a_singleton_and_a_dead_holders_lock_is_taken_over(monkeypatch: pytest.MonkeyPatch) -> None:
    with forgefeed.held() as first:
        assert first
        assert forgefeed.running()
        with forgefeed.held() as second:
            assert not second, 'PLANTED CONTROL: a live holder keeps the lock'
    assert not forgefeed.running()
    with forgefeed.held() as first:
        assert first
        monkeypatch.setattr(forgefeedstatus, 'still_the_same_process', lambda _pid, _created: False)
        with forgefeed.held() as taken:
            assert taken, 'a dead holder (crashed watcher) is taken over'


def test_start_detaches_only_when_no_watcher_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: os.PathLike) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(forgefeed, 'stable_python', lambda: (Path(tmp_path), Path(tmp_path) / 'python'))
    monkeypatch.setattr(forgefeed, 'detach_argv', lambda _root, args, **_k: started.append(args))
    assert forgefeed.ensure()
    assert started == [['-m', 'dev_lab.dev.forgefeed', 'run']]
    with forgefeed.held():
        assert not forgefeed.ensure(), 'PLANTED CONTROL: a running watcher is not started twice'
    assert len(started) == 1


def test_run_polls_until_it_yields_its_venv() -> None:
    forge = StateForge()
    _open(forge)
    status_post(forge, SHA, context='tests/base', state='failure', description='boom')
    polls = iter(['', '', 'venv update pending'])
    swept: list[int] = []
    code = forgefeed.run(
        clients=lambda _f: forge,
        every_s=0,
        sleep=lambda _s: None,
        yielding=lambda: next(polls),
        sweep=lambda: swept.append(1) or ['reap: stopped 7 hook-dispatch and its tree (1 gone)'],
    )
    assert code == forgefeed.YIELDED
    assert swept == [1, 1], 'the orphan reap runs on every tick: leaks never wait for a session start'
    assert len(_forgefeed_inbox.take_unread('s1')) == 1
    assert not forgefeed.running(), 'the lock is released on exit'


def test_the_prompt_hook_surfaces_unread_events_once(capsys: pytest.CaptureFixture[str]) -> None:
    forge = StateForge()
    key = _open(forge)
    payload = json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': 's1'})
    assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
    assert capsys.readouterr().out == '', 'PLANTED CONTROL: an empty inbox says nothing'
    status_post(forge, SHA, context='tests/base', state='failure', description='boom')
    forgefeed.poll_once(clients=lambda _f: forge, now=1.0)
    assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
    said = json.loads(capsys.readouterr().out)['hookSpecificOutput']
    assert said['hookEventName'] == 'UserPromptSubmit'
    assert key in said['additionalContext']
    assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
    assert capsys.readouterr().out == ''


# --- D81: one issues-since read per repository, routed to tasks by inline label ----------------------------------

HOST = 'forge.example'


class RepoForge:
    """One repository's ``issues`` listing; it counts every request and answers 304 to a matching ETag."""

    def __init__(self, rows: list[dict], *, name: str = 'r', etag: str = 'v1') -> None:
        """*rows* is what ``issues?since=`` returns; *etag* the version the forge reports for it."""
        self.forge = Forge(HOST, 'o', name)
        self.backend = SimpleNamespace(api_root='/api/v1')
        self.repo = f'/api/v1/repos/o/{name}'
        self.rows, self.etag = rows, etag
        self.calls: list[str] = []

    def call_conditional(self, method: str, path: str, etag: str = '') -> tuple[int, str, object]:
        assert method == 'GET'
        assert path.startswith(f'{self.repo}/issues?'), 'only the repository listing is ever read'
        self.calls.append(path)
        if etag and etag == self.etag:
            return 304, etag, None
        return 200, self.etag, self.rows

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        msg = f'no other read is made: {method} {path}'
        raise AssertionError(msg)


def _row(number: int, updated: str, labels: tuple[str, ...] = (), *, pull: bool = False) -> dict:
    row = {
        'number': number,
        'title': f'thread {number}',
        'updated_at': updated,
        'labels': [{'name': n} for n in labels],
    }
    return row | ({'pull_request': {}} if pull else {})


def _alpha() -> list[str]:
    return _forgefeed_inbox.take_task_unread('s1', 'alpha')


def _hear(*forges: RepoForge) -> tuple[str, ...]:
    by = {f.forge: f for f in forges}
    return _forgefeed_hear.hear_feed(lambda f: by[f], list(by))


def test_one_read_per_repository_whatever_the_number_of_subscribed_issues() -> None:
    rows = [_row(n, f'2026-11-18T10:{n:02d}:00Z', ('task:alpha',)) for n in range(1, 31)]
    one, two = RepoForge(rows), RepoForge([], name='q')
    _hear(one, two)
    assert (len(one.calls), len(two.calls)) == (1, 1), 'one request per repository per tick, labels inline'
    per_issue_shape = len(rows)  # the retired shape read every subscribed issue (or its labels) each tick
    assert len(one.calls) + len(two.calls) < per_issue_shape, 'PLANTED CONTROL: per-issue reads fail this bound'
    assert len(_alpha()) == len(rows)


class DownForge(RepoForge):
    """A repository whose listing fails every retry, as an unreachable forge does."""

    def call_conditional(self, method: str, path: str, etag: str = '') -> tuple[int, str, object]:
        msg = f'GET {path}: gave up after 3 of 3 attempts'
        raise OSError(msg)


def test_a_repository_the_forge_cannot_answer_is_a_fault_and_the_others_are_still_heard() -> None:
    """PLANTED: the down repository sorts FIRST, so a raise would stop the tick before the healthy one is read."""
    down = DownForge([], name='a-down')
    up = RepoForge([_row(1, '2026-11-18T10:00:00Z', ('task:alpha',))], name='z-up')
    faults: list[str] = []
    heard = _forgefeed_hear.hear_feed(lambda f: {down.forge: down, up.forge: up}[f], [down.forge, up.forge], faults)
    assert heard == (up.forge.identity,)
    (fault,) = faults
    assert 'a-down feed' in fault
    assert any('#1 ' in line for line in _alpha())


def test_mail_is_heard_while_a_tick_is_still_at_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-27: a tick of 14 minutes heard mail once, at its start. PLANTED: a tick that waits for mail."""
    passes: list[str] = []
    twice = threading.Event()

    def heard(_clients: object, _forges: object) -> list[tuple[str, str]]:
        passes.append('mail')
        if len(passes) == 1:
            msg = 'the server does not answer'
            raise OSError(msg)
        twice.set()
        return []

    monkeypatch.setattr(_forgefeed_mail, 'hear_mail', heard)
    monkeypatch.setattr(_forgefeed_mail, 'beside', functools.partial(_forgefeed_mail.beside, every_s=0.01))
    monkeypatch.setattr(forgefeed, 'poll_once', lambda **_k: twice.wait(20) or pytest.fail('mail waited for the tick'))
    yields = iter(['', 'stop'])
    forgefeed.run(
        clients=lambda _f: StateForge(), every_s=0, sleep=lambda _s: None, yielding=lambda: next(yields),
        sweep=list,
    )  # fmt: skip
    assert len(passes) >= 2, 'and a pass that failed did not end the hearing'
    ended = len(passes)
    time.sleep(0.05)
    assert len(passes) == ended, 'the thread ends with the hearer'


def test_a_process_that_is_not_the_hearer_hears_no_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_forgefeed_mail, 'hear_mail', lambda *_a: pytest.fail('two processes at one cursor'))
    with _forgefeed_mail.beside(lambda _f: StateForge(), list, on=False, every_s=0.01):
        time.sleep(0.05)


class RateLimitedForge(RepoForge):
    """A repository whose ISSUE LISTING is rate-limited past every retry: netverb's ForgeCallFailed, exit 403."""

    def call_conditional(self, method: str, path: str, etag: str = '') -> tuple[int, str, object]:
        limited = Attempt(3, 403, 'API rate limit exceeded', Diagnosis.RATE_LIMITED)
        raise ForgeCallFailed(Report(('GET', f'/repos/{path}'), (limited,), 3))


def test_a_rate_limited_issue_listing_is_a_beat_fault_and_the_tick_delivers_the_other_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PLANTED: a ForgeCallFailed out of one repo's ``issues?`` sweep killed the hearer (crash.json, 2026-12-03).

    The limited repository sorts FIRST, so an escaping raise would stop the tick before the healthy one.
    """
    limited = RateLimitedForge([], name='a-limited')
    up = RepoForge([_row(1, '2026-11-18T10:00:00Z', ('task:alpha',))], name='z-up')
    by = {limited.forge: limited, up.forge: up}
    monkeypatch.setattr(forgefeed, '_forges', lambda: list(by))
    forgefeed.poll_once(clients=lambda f: by[f], now=100.0)
    beat = json.loads(forgefeedstatus.beat_path().read_text(encoding='utf-8'))
    assert beat['hosts'] == [up.forge.identity]
    (fault,) = beat['faults']
    assert 'a-limited feed' in fault
    assert any('#1 ' in line for line in _alpha())


def test_a_labeled_thread_reaches_its_tasks_sessions_and_an_unlabeled_one_reaches_none() -> None:
    _hear(
        RepoForge([_row(3, '2026-11-18T10:00:00Z', ('task:alpha', 'bug')), _row(4, '2026-11-18T10:01:00Z', ('bug',))])
    )
    said = _alpha()
    assert any('#3 ' in line for line in said)
    assert not any('#4 ' in line for line in said), 'PLANTED CONTROL: an unlabeled thread is routed nowhere'
    assert _forgefeed_inbox.take_task_unread('s2', 'beta') == [], 'PLANTED CONTROL: an unnamed task hears nothing'


def test_an_owner_named_issue_reaches_its_roles_sessions_without_a_subscribe() -> None:
    """v1 #442: ``[integrator-tracked] ... (owner toolchain, ...)`` carried no label: the owning role never heard it."""
    sessionfeed.subscribe('s7', tasks=('toolchain',))
    tracked = _row(5, '2026-11-30T10:00:00Z') | {'title': '[integrator-tracked] HARNESS (owner toolchain, one task)'}
    by_body = _row(6, '2026-11-30T10:01:00Z') | {'body': 'plan\nowner: Toolchain\n'}
    prose = _row(7, '2026-11-30T10:02:00Z') | {'title': 'the owner toolchain asked', 'body': 'the owner: of it'}
    _hear(RepoForge([tracked, by_body, prose]))
    said = _forgefeed_inbox.take_unread('s7')
    assert any('#5 ' in line for line in said), 'the title names the owner'
    assert any('#6 ' in line for line in said), 'an owner: body line names it too'
    assert not any('#7 ' in line for line in said), 'PLANTED CONTROL: prose naming an owner routes nowhere'
    assert _forgefeed_inbox.take_unread('s8') == [], 'PLANTED CONTROL: a session of no such role hears nothing'


def test_a_task_issue_reaches_its_owner_seat_by_its_owner_label() -> None:
    """v1 #442 item 2: a task issue's ``owner:<seat>`` label routes its events to that seat, no manual binding."""
    sessionfeed.subscribe('s9', tasks=('toolchain',))
    labeled = _row(8, '2026-11-30T10:03:00Z', ('owner:Toolchain', 'state:active')) | {'body': 'owner: other'}
    _hear(RepoForge([labeled, _row(9, '2026-11-30T10:04:00Z', ('state:active',))]))
    said = _forgefeed_inbox.take_unread('s9')
    assert any('#8 ' in line for line in said), 'the owner label routes it, before any body line'
    assert not any('#9 ' in line for line in said), 'PLANTED CONTROL: a task issue with no owner label routes nowhere'


def test_the_cursor_resumes_per_repository_and_a_thread_at_the_cursor_is_not_heard_twice() -> None:
    forge = RepoForge([_row(3, '2026-11-18T10:00:00Z', ('task:alpha',))])
    _hear(forge)
    assert 'since=' not in forge.calls[0], 'PLANTED CONTROL: the first read has no cursor'
    forge.etag = 'v2'  # the forge answers again, with the same row at the cursor
    _hear(forge)
    assert forge.calls[-1].endswith('&since=2026-11-18T10:00:00Z')
    assert forgethreads.cursor(forge.forge) == '2026-11-18T10:00:00Z'
    assert len([line for line in _alpha() if '#3 ' in line]) == 1, 'not heard again at the cursor'


def test_a_304_to_the_stored_etag_costs_nothing() -> None:
    forge = RepoForge([_row(3, '2026-11-18T10:00:00Z', ('task:alpha',))])
    _hear(forge)
    _alpha()
    _hear(forge)
    assert len(forge.calls) == 2
    assert _alpha() == [], 'a 304 delivers nothing'
    forge.etag = 'v2'
    forge.rows = [_row(5, '2026-11-18T11:00:00Z', ('task:alpha',))]
    _hear(forge)
    assert any('#5 ' in line for line in _alpha()), 'PLANTED CONTROL: a new version is read'


def test_a_comment_is_an_echo_only_to_the_session_that_posted_it() -> None:
    """Several sessions on one workstation coordinate through the forge: one's comment is another's news."""
    thread = f'{Forge(HOST, "o", "r").identity}#3'
    for session in ('s-poster', 's-peer'):
        sessionfeed.subscribe(session, threads=(thread,))
    forgethreads.record_own(thread, at=1_794_996_000.0, session='s-poster')  # 2026-11-18T10:00:00Z
    _hear(RepoForge([_row(3, '2026-11-18T10:00:02Z')]))
    assert _forgefeed_inbox.take_unread('s-poster') == [], 'PLANTED CONTROL: its own words are never news to it'
    assert [line.split(' ')[0] for line in _forgefeed_inbox.take_unread('s-peer')] == [thread], (
        'another session on the same machine hears the comment'
    )


def test_the_comment_door_records_the_posting_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgethreads.native_session, 'session_of', lambda: 's-poster')
    forgethreads.record_own('k#1', at=5.0)
    assert forgethreads.own() == {'k#1': [(5.0, 's-poster')]}


def test_every_session_on_a_tasks_branch_hears_its_events_once(
    tmp_path: os.PathLike, capsys: pytest.CaptureFixture[str]
) -> None:
    """No binding store (2026-11-23): the inbox hook reads the task of the payload cwd's branch, per-session cursor."""
    ledger = plant_ledger()
    open_task(ledger, 'gamma')
    _hear(RepoForge([_row(9, '2026-11-18T10:00:00Z', ('task:gamma',))]))
    assert _alpha() == [], 'PLANTED CONTROL: another task hears nothing'
    assert any('#9' in line for line in _forgefeed_inbox.task_pending('gamma'))
    work = on_branch(Path(tmp_path) / 'work', 'pr/gamma/x')
    for session in ('s3', 's4'):
        payload = json.dumps({'session_id': session, 'cwd': str(work)})
        assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
        assert '#9' in json.loads(capsys.readouterr().out)['hookSpecificOutput']['additionalContext']
        assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
        assert capsys.readouterr().out == '', 'heard once per session'


def test_a_pr_a_session_pushed_is_routed_to_the_task_its_branch_names() -> None:
    forge = RepoForge([_row(5, '2026-11-18T10:00:00Z', pull=True), _row(6, '2026-11-18T10:00:00Z', pull=True)])
    assert sessionprs.record_pr('s1', forge.forge, 5, branch='pr/alpha/x', sha=SHA)
    assert sessionprs.record_pr('s1', forge.forge, 6, branch='pr/flat', sha=SHA)
    _hear(forge)
    said = _alpha()
    assert any('#5 ' in line for line in said)
    assert not any('#6 ' in line for line in said), 'PLANTED CONTROL: a flat head names no task'


def test_the_tick_is_the_machine_files_setting_and_a_bad_value_is_refused_by_name() -> None:
    assert forgefeed.tick_s({}) == forgefeed.DEFAULT_TICK_S == 120
    assert forgefeed.tick_s({'tick': '1 min'}) == 60
    assert forgefeed.tick_s({'tick': '90 s'}) == 90
    for bad in ('0 s', '-5 s', 60, '60', True, '1 GiB'):
        with pytest.raises(ValueError, match=r'\[forgefeed\] tick = '):
            forgefeed.tick_s({'tick': bad})  # PLANTED CONTROL: each non-positive or unitless value is refused
    with pytest.raises(ValueError, match=r'tick_s = 60 is retired.*write tick = "60 s"'):
        forgefeed.tick_s({'tick_s': 60})


def test_one_unlistable_row_is_reported_and_the_hearer_keeps_hearing_the_rest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #1 comment 62476: one closed PR /pulls never listed raised ListingIncomplete and killed the whole hearer."""
    forge = StateForge()
    healthy = _open(forge, 's1')
    bad = _open(forge, 's2', 'pr/v1-migration/s1-runtime')
    status_post(forge, SHA, context='tests/base', state='failure', description='boom')
    real = sessionpoll.pull_of

    def pull_of(session: str, row: sessionprs.Row, client: Client) -> tuple[sessionprs.Row, PullRequest | None]:
        if row.branch == 'pr/v1-migration/s1-runtime':
            msg = '/pulls lists no closed PR for pr/v1-migration/s1-runtime'
            raise ListingIncomplete(msg)
        return real(session, row, client)

    monkeypatch.setattr(sessionpoll, 'pull_of', pull_of)
    forgefeed.poll_once(clients=lambda _f: forge, now=100.0)
    assert any(line.startswith(healthy) for line in _forgefeed_inbox.take_unread('s1')), 'the healthy row is heard'
    faults = json.loads(forgefeedstatus.beat_path().read_text(encoding='utf-8'))['faults']
    assert len(faults) == 1
    assert bad in faults[0]
    assert 'pr/v1-migration/s1-runtime' in faults[0]
    assert 'lists no closed PR' in faults[0]
    assert 'lists no closed PR' in capsys.readouterr().err
    assert any('lists no closed PR' in line for line in forgefeedstatus._hearer(100.0))


def test_start_reports_a_hearer_that_dies_in_its_first_tick(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def spawn_and_die() -> bool:
        forgefeed.record_crash(RuntimeError('boom at the first tick'))
        return True

    monkeypatch.setattr(forgefeed, 'ensure', spawn_and_die)
    monkeypatch.setattr(forgefeed, 'HEARTBEAT_S', 0.5)
    assert forgefeed.main(['start']) == 1
    said = capsys.readouterr()
    assert 'started' not in said.out
    assert 'boom at the first tick' in said.err


def test_start_says_started_once_the_spawned_hearer_ticks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def spawn_and_tick() -> bool:
        forgefeedstatus.beat_path().parent.mkdir(parents=True, exist_ok=True)
        forgefeedstatus.beat_path().write_text(json.dumps({'at': 4e9}), encoding='utf-8')
        return True

    monkeypatch.setattr(forgefeed, 'ensure', spawn_and_tick)
    assert forgefeed.main(['start']) == 0
    assert 'forgefeed: started' in capsys.readouterr().out


@pytest.mark.parametrize('verb', ['subscribe', 'await', 'status', 'start', 'run', 'task-pending'])
@pytest.mark.parametrize('flag', ['--help', '-h'])
def test_help_on_each_subverb_prints_the_usage_and_exits_0(
    verb: str, flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #1465: ``subscribe --help`` was refused as "--help is no subscription", with no command to run."""
    assert forgefeed.main([verb, flag]) == 0
    said = capsys.readouterr()
    assert said.out.startswith('usage: python -m dev_lab.dev.forgefeed')
    assert 'subscribe [--session <id>] task:<slug>' in said.out
    assert said.err == ''


def test_a_malformed_subscription_names_the_invocation(capsys: pytest.CaptureFixture[str]) -> None:
    assert forgefeed.main(['subscribe', 'nonsense']) == 2
    assert 'subscribe [--session <id>] task:<slug>' in capsys.readouterr().err


def test_await_subscribes_a_session_deaf_to_its_task_and_then_delivers_its_events(
    tmp_path: os.PathLike, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #705: a seat subscribed only to PR threads awaited deaf to its task; await now subscribes it, in one line."""
    open_task(plant_ledger(), 'gamma')
    monkeypatch.chdir(on_branch(Path(tmp_path) / 'work', 'pr/gamma/x'))
    sessionfeed.subscribe('s5', threads=('f/o/r#1',))
    sessionfeed.subscribe('s6', tasks=('alpha',))
    assert forgefeed.main(['await', '--session', 's5', '--timeout', '1 s']) == 0
    assert 'subscribed it to task:gamma' in capsys.readouterr().out
    assert sessionfeed.subscriptions('s5').tasks == {'gamma'}
    _hear(RepoForge([_row(9, '2026-11-18T10:00:00Z', ('task:gamma',))]))
    assert forgefeed.main(['await', '--session', 's5', '--timeout', '1 s']) == 0
    said = capsys.readouterr().out
    assert '#9' in said
    assert 'subscribed it' not in said, 'heard once: no second line'
    assert forgefeed.main(['await', '--session', 's6', '--timeout', '1 s']) == 0
    assert 'subscribed it' not in capsys.readouterr().out
    assert sessionfeed.subscriptions('s6').tasks == {'alpha'}, 'PLANTED CONTROL: a session hearing a task is unchanged'


def test_await_names_the_subscribe_door_when_no_task_resolves(
    tmp_path: os.PathLike, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plant_ledger()
    monkeypatch.chdir(on_branch(Path(tmp_path) / 'work', 'pr/flat'))
    assert forgefeed.main(['await', '--session', 's7', '--timeout', '1 s']) == 0
    assert 'forgefeed subscribe --session s7 task:<slug>' in capsys.readouterr().out
    assert not sessionfeed.subscriptions('s7').tasks


# --- WS5 2026-12-04: the hearer said "running" for 3.6 h while no tick ended (unbounded ticks under a rate limit) -----


def test_a_tick_past_its_budget_beats_and_resumes_the_next_tick_where_it_stopped() -> None:
    """One tick reads at most its budget; the sessions it did not reach are read first by the next tick."""
    forge = StateForge()
    first, second = _open(forge, 's1'), _open(forge, 's2', 'pr/y')
    status_post(forge, SHA, context='tests/base', state='failure', description='boom')
    ticks = iter(range(1000))
    forgefeed.poll_once(clients=lambda _f: forge, now=100.0, budget_s=0.5, clock=lambda: float(next(ticks)))
    beat = json.loads(forgefeedstatus.beat_path().read_text(encoding='utf-8'))
    assert beat['at'] == 100.0, 'a tick past its budget still beats'
    assert beat['resume'] == 's2'
    assert any('budget' in fault and 's2' in fault for fault in beat['faults']), 'the deferral is said, with whom'
    assert any(line.startswith(first) for line in _forgefeed_inbox.take_unread('s1'))
    assert _forgefeed_inbox.take_unread('s2') == [], 'PLANTED CONTROL: the budget stopped before s2'
    forgefeed.poll_once(clients=lambda _f: forge, now=200.0, budget_s=0.5, clock=lambda: float(next(ticks)))
    assert any(line.startswith(second) for line in _forgefeed_inbox.take_unread('s2')), 'the next tick starts at s2'
    forgefeed.poll_once(clients=lambda _f: forge, now=300.0)
    beat = json.loads(forgefeedstatus.beat_path().read_text(encoding='utf-8'))
    assert 'resume' not in beat, 'a whole tick resumes none'


def test_the_budget_stops_inside_a_session_before_its_next_row() -> None:
    forge = StateForge()
    _open(forge, 's1')
    _open(forge, 's1', 'pr/y')
    read: list[str] = []
    real = sessionpoll.pull_of

    def pull_of(session: str, row: sessionprs.Row, client: Client) -> tuple[sessionprs.Row, PullRequest | None]:
        read.append(row.branch)
        return real(session, row, client)

    ticks = iter(range(1000))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sessionpoll, 'pull_of', pull_of)
        forgefeed.poll_once(clients=lambda _f: forge, now=100.0, budget_s=0.5, clock=lambda: float(next(ticks)))
    assert len(read) == 1, 'one row read, then the budget was spent'


def test_run_holds_the_lock_with_its_start_and_its_watchdog() -> None:
    seen: list[dict] = []

    def yielding() -> str:
        seen.append(json.loads(forgefeedstatus.lock_path().read_text(encoding='utf-8')))
        return 'stop'

    forgefeed.run(clients=lambda _f: StateForge(), every_s=7, sleep=lambda _s: None, yielding=yielding)
    assert seen[0]['stall_s'] == forgefeed.STALL_INTERVALS * 7
    assert isinstance(seen[0]['at'], float)


def _plant_lock(at: float) -> None:
    forgefeedstatus.lock_path().parent.mkdir(parents=True, exist_ok=True)
    held = {'pid': os.getpid(), 'created': creation_stamp(os.getpid()), 'at': at}
    forgefeedstatus.lock_path().write_text(json.dumps(held), encoding='utf-8')


def test_start_says_started_at_the_hearers_first_heartbeat_not_its_first_tick(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def spawn_and_lock() -> bool:
        _plant_lock(4e9)
        return True

    monkeypatch.setattr(forgefeed, 'ensure', spawn_and_lock)
    monkeypatch.setattr(forgefeed, 'HEARTBEAT_S', 0.5)
    assert forgefeed.main(['start']) == 0
    assert 'forgefeed: started' in capsys.readouterr().out


def test_start_with_no_heartbeat_fails_loud_with_the_hearers_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def spawn_and_vanish() -> bool:
        forgefeed.stderr_path().parent.mkdir(parents=True, exist_ok=True)
        said = 'Traceback' + chr(10) + 'OSError: the box is gone' + chr(10)
        forgefeed.stderr_path().write_text(said, encoding='utf-8')
        return True

    monkeypatch.setattr(forgefeed, 'ensure', spawn_and_vanish)
    monkeypatch.setattr(forgefeed, 'HEARTBEAT_S', 0.3)
    assert forgefeed.main(['start']) == 1
    said = capsys.readouterr()
    assert 'started' not in said.out
    assert 'OSError: the box is gone' in said.err
    assert 'no heartbeat within' in said.err


def test_already_running_is_said_only_of_a_hearer_that_serves(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(forgefeed, 'ensure', lambda: False)
    assert forgefeed.main(['start']) == 1, 'no live hearer: never "already running"'
    assert 'already running' not in capsys.readouterr().out
    _plant_lock(4e9)
    assert forgefeed.main(['start']) == 0
    assert f'already running (pid {os.getpid()}' in capsys.readouterr().out, 'PLANTED CONTROL'


def test_a_hearer_dying_before_its_loop_records_its_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_root: Path) -> object:
        msg = 'no forge credentials'
        raise ValueError(msg)

    monkeypatch.setattr(forgefeed, 'clients_at', broken)
    monkeypatch.setattr(forgefeed.sys, 'stderr', forgefeed.sys.stderr)
    with pytest.raises(ValueError, match='no forge credentials'):
        forgefeed.main(['run'])
    assert 'no forge credentials' in json.loads(forgefeed.crash_path().read_text(encoding='utf-8'))['error']
    assert 'no forge credentials' in forgefeed.stderr_path().read_text(encoding='utf-8')


def test_a_dead_hearer_is_named_in_the_deaf_cause_with_the_restart_door() -> None:
    forgefeed.record_crash(RuntimeError('boom'))
    ((cause, door),) = forgefeedstatus.hearer_faults(1e10)
    assert 'it died: RuntimeError: boom' in cause
    assert 'forgefeed start' in door


# --- a seat named by role in a board comment is woken (BOARD-SEAT-WAKE) -------------------------------------------


class BoardForge(RepoForge):
    """A repository whose listing holds board issues, and which answers each board's comments since a cursor."""

    def __init__(self, rows: list[dict], comments: dict[int, list[dict]], **kwargs: object) -> None:
        """*comments* maps an issue number to its comments, oldest first."""
        super().__init__(rows, **kwargs)  # type: ignore[arg-type]
        self.backend = SimpleNamespace(api_root='/api/v1', page_param='limit')
        self.comments = comments

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        assert method == 'GET'
        self.calls.append(path)
        route = path.partition('?')[0]
        if '/issues/comments/' in route:
            wanted = int(route.rsplit('/', 1)[1])
            return next(c for rows in self.comments.values() for c in rows if c['id'] == wanted)
        number = int(route.removeprefix(f'{self.repo}/issues/').split('/')[0])
        return self.comments.get(number, [])


def _comment(ident: int, number: int, body: str, created: str = '2026-12-08T10:00:00Z') -> dict:
    return {'id': ident, 'issue_url': f'/repos/o/r/issues/{number}', 'user': {'login': 'u'}, 'body': body,
            'created_at': created}  # fmt: skip


def _seated(**sessions: str) -> None:
    """A ledger whose task ``t-<seat>`` is held by each seat, each session subscribed to its seat's task."""
    ledger = plant_ledger()
    for session, seat in sessions.items():
        slug = f't-{seat.lower()}'
        open_task(ledger, slug, extra=f'seat: {seat}\n')
        sessionfeed.subscribe(session, tasks=(slug,))


def test_seat_labels_are_read_from_the_bold_line_grammar_against_the_ledger() -> None:
    seats = frozenset({'WSa-2', 'WS5-1', 'WS5-4'})
    named = _forgefeed_hear.named_seats
    assert named('**WSa-2:** please rebase', seats) == {'WSa-2'}
    assert named('intro\n**WS5-1 or WS5-4:** take #12', seats) == {'WS5-1', 'WS5-4'}
    assert named('text **WSa-2:** mid-line', seats) == set(), 'PLANTED CONTROL: only at the start of a line'
    assert named('**Note:** nothing', seats) == set(), 'PLANTED CONTROL: a label the ledger does not seat'
    assert named('WSa-2: plain', seats) == set(), 'PLANTED CONTROL: not bold'


def test_a_board_comment_naming_a_seat_wakes_that_seats_sessions_once() -> None:
    _seated(s_eng='WSa-2', s_five='WS5-1', s_other='WS9')
    board = _row(3408, '2026-12-08T10:00:00Z', ('board',))
    plain = _row(77, '2026-12-08T10:00:00Z')
    forge = BoardForge(
        [board, plain],
        {3408: [_comment(501, 3408, '**WSa-2:** rebase on #12\nmore'), _comment(502, 3408, '**WS5-1 or WS9:** go')],
         77: [_comment(503, 77, '**WSa-2:** not a board')]},
    )  # fmt: skip
    _hear(forge)
    eng = _forgefeed_inbox.take_unread('s_eng')
    assert len(eng) == 1
    assert 'comment 501' in eng[0]
    assert 'rebase on #12' in eng[0]
    assert 'more' not in eng[0], 'the first line only'
    assert [line for line in _forgefeed_inbox.take_unread('s_five') if 'comment 502' in line]
    assert [line for line in _forgefeed_inbox.take_unread('s_other') if 'comment 502' in line]
    assert not any('503' in c for c in forge.calls), 'PLANTED CONTROL: a non-board issue reads no comments'
    forge.etag = 'v2'
    forge.rows = [board | {'updated_at': '2026-12-08T10:05:00Z'}]
    _hear(forge)
    assert _forgefeed_inbox.take_unread('s_eng') == [], 'PLANTED CONTROL: a comment wakes a session once'


def test_notify_wakes_the_named_seat_and_refuses_an_unseated_label(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seated(s_eng='WSa-2', s_five='WS5-1')
    forge = BoardForge([], {3408: [_comment(601, 3408, 'please look\nat #9')]})
    monkeypatch.setattr(forgefeed, 'clients_at', lambda _root: lambda _f: forge)
    url = f'https://{HOST}/o/r/issues/3408#issuecomment-601'
    assert forgefeed.main(['notify', 'WSa-2', url]) == 0
    (line,) = _forgefeed_inbox.take_unread('s_eng')
    assert 'comment 601' in line
    assert 'please look' in line
    assert _forgefeed_inbox.take_unread('s_five') == [], 'PLANTED CONTROL: another seat is not woken'
    assert forgefeed.main(['notify', 'WSa-2', url]) == 0
    assert _forgefeed_inbox.take_unread('s_eng') == [], 'delivered once per session'
    capsys.readouterr()
    assert forgefeed.main(['notify', 'Nobody', url]) == 1
    assert 'Nobody' in capsys.readouterr().err, 'an unseated label is refused by name'

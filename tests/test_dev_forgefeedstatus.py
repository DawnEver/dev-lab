"""v1 #2 -- TASK-HEARS-ITS-FORGE-EVENTS was not effective: the hearer's stable start, its status, and its doors.

Observed on a fresh workstation: no hearer ran and nothing said so; one started by hand ran from a worktree venv;
``task-pending <slug>`` printed only the usage line; nothing answered "is my task subscribed, is the hearer alive".
Each test plants the case its check must say no to.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from _forge_fake import run_git
from _forge_state import FORGE, StateForge

from dev_lab.dev import _forgefeed_inbox, forgefeed, forgefeedstatus, forgeissuepr, sessionfeed, sessionprs
from dev_lab.dev.forge import Transport
from dev_lab.dev.forgefeedstatus import NoStableInterpreter, stable_python, status, unheard_notice
from dev_lab.dev.forgework import Client
from dev_lab.dev.issuekind import create
from dev_lab.dev.venvpath import VENV_LAYOUTS

_INTERPRETER = VENV_LAYOUTS[os.name]


def _tool_checkout(tmp_path: Path, *, venv: bool) -> Path:
    """The dev-lab checkout the machine file declares under ``[repos]``: the hearer's tool environment."""
    tool = tmp_path / 'dev-lab'
    tool.mkdir()
    if venv:
        python = tool.joinpath(*_INTERPRETER)
        python.parent.mkdir(parents=True)
        python.write_text('', encoding='utf-8')
    return tool


def _empty_root_with_lane(tmp_path: Path) -> tuple[Path, Path]:
    """A host layout whose main tree is an EMPTY root (no pyproject, no venv) and a lane worktree with its own venv."""
    main = tmp_path / 'main'
    main.mkdir()
    run_git(main, 'init', '-q', '-b', 'main')
    run_git(main, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'root')
    lane = main / '.claude' / 'worktrees' / 'lane'
    run_git(main, 'worktree', 'add', '-q', '-b', 'pr/lane/x', str(lane))
    lane_python = lane.joinpath(*_INTERPRETER)
    lane_python.parent.mkdir(parents=True)
    lane_python.write_text('', encoding='utf-8')
    return main, lane


def test_an_empty_root_host_starts_the_hearer_from_the_declared_dev_lab_tool_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, lane = _empty_root_with_lane(tmp_path)
    tool = _tool_checkout(tmp_path, venv=True)
    repos = {'dev-lab': str(tool), 'other': str(main)}
    found, python = stable_python(repos)
    assert found.resolve() == tool.resolve()
    assert python.resolve() == tool.joinpath(*_INTERPRETER).resolve()
    for tree in (main, lane):
        assert tree.resolve() not in python.resolve().parents, 'PLANTED CONTROL: never the caller tree or its lane'
    monkeypatch.setattr(forgefeedstatus, 'section', lambda name: repos if name == 'repos' else {})
    started: list[tuple[Path, list[str], Path]] = []
    monkeypatch.setattr(forgefeed, 'detach_argv', lambda root, args, python: started.append((root, args, python)))
    monkeypatch.setattr(forgefeed, 'part', lambda name: tmp_path / 'home' / name)
    assert forgefeed.ensure()
    assert [(r.resolve(), p.resolve()) for r, _a, p in started] == [
        ((tmp_path / 'home' / 'state').resolve(), python.resolve())
    ]
    for tree in (tool, main, lane):
        assert tree.resolve() not in started[0][0].resolve().parents, 'the hearer never runs inside a checkout'


@pytest.mark.parametrize('verb', ['run', 'start'])
def test_the_hearer_leaves_the_checkout_it_was_launched_from_for_a_neutral_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    """A hearer whose cwd is a checkout holds it under TREE-HAS-A-LIVE-RUN: it runs in the machine state dir."""
    _main, lane = _empty_root_with_lane(tmp_path)
    monkeypatch.chdir(lane)
    monkeypatch.setattr(forgefeed, 'part', lambda name: tmp_path / 'home' / name)
    seen: list[Path] = []
    monkeypatch.setattr(forgefeed, '_run_logged', lambda: seen.append(Path.cwd()) or 0)
    monkeypatch.setattr(forgefeed, '_start', lambda: seen.append(Path.cwd()) or 0)
    assert forgefeed.entry([verb]) == 0
    assert [one.resolve() for one in seen] == [(tmp_path / 'home' / 'state').resolve()]
    assert lane.resolve() not in seen[0].resolve().parents
    monkeypatch.setattr(forgefeed, 'part', lambda _name: (_ for _ in ()).throw(OSError('no home')))
    assert forgefeed.neutral_dir() == Path.home(), 'no machine state dir: the user home'


def test_no_declared_tool_env_refuses_naming_the_door_and_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _main, lane = _empty_root_with_lane(tmp_path)
    with pytest.raises(NoStableInterpreter, match=r'\[repos\] dev-lab'):
        stable_python({})  # PLANTED CONTROL: nothing declared
    with pytest.raises(
        NoStableInterpreter, match=r'cd <that checkout> && <a python with dev_lab> -m dev_lab\.dev\.dep'
    ):
        stable_python({})
    (tmp_path / 'bare').mkdir()
    missing = _tool_checkout(tmp_path / 'bare', venv=False)
    with pytest.raises(NoStableInterpreter) as bare:
        stable_python({'dev-lab': str(missing)})
    assert f'cd {missing} && <a python with dev_lab> -m dev_lab.dev.dep --bootstrap {missing}' in str(bare.value)
    tool = _tool_checkout(tmp_path, venv=False)
    started: list[object] = []
    monkeypatch.setattr(forgefeed, 'detach_argv', lambda *a, **_k: started.append(a))
    monkeypatch.setattr(forgefeedstatus, 'section', lambda name: {'dev-lab': str(tool)} if name == 'repos' else {})
    with pytest.raises(NoStableInterpreter, match='forgefeed start'):
        forgefeed.ensure()
    payload = json.dumps({'hook_event_name': 'SessionStart', 'cwd': str(lane)})
    assert forgefeed.main(['session-start'], stdin=io.StringIO(payload)) == 0
    said = capsys.readouterr().out
    assert 'forgefeed start' in said, 'the hook says what to do'
    assert 'dep --bootstrap' in said
    assert started == [], 'never fell back to the lane venv'


def test_status_says_whether_the_hearer_runs_and_how_to_start_it() -> None:
    def ask() -> str:
        return '\n'.join(status(None, clients=lambda _f: StateForge(), forges=[], pending=lambda _s: []))

    assert 'NOT running' in ask()
    assert 'forgefeed start' in ask()
    with forgefeed.held() as mine:
        assert mine
        said = ask()
    assert f'running, pid {os.getpid()}' in said, 'the live holder, by pid'
    assert 'NOT running' not in said
    assert 'forgefeed status <slug>' in said, 'no task named: says how to name one'


def test_status_lists_a_tasks_subscribed_issues_and_its_queue() -> None:
    forge = StateForge()
    forge.add_issue('plain')
    tagged = create(forge, 'mine', '', 'need', ['task:v1'])
    create(forge, 'theirs', '', 'need', ['task:other'])
    lines = status('v1', clients=lambda _f: forge, forges=[FORGE], pending=lambda _s: ['e1', 'e2'])
    said = '\n'.join(lines)
    assert f'{FORGE.identity}#{tagged.number} mine' in said
    assert 'theirs' not in said, 'PLANTED CONTROL: the issue of another task'
    assert 'plain' not in said, 'PLANTED CONTROL: an unlabeled issue'
    assert '2 event(s) kept' in said
    none = '\n'.join(status('nobody', clients=lambda _f: forge, forges=[FORGE], pending=lambda _s: []))
    assert '0 open thread(s)' in none
    assert 'forge issue label <N> --add task:nobody' in none, 'an unsubscribed task is told how to subscribe'


def test_a_task_label_written_while_no_hearer_runs_names_the_start_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert 'forgefeed start' in (unheard_notice(['kind:need', 'task:v1']) or '')
    assert unheard_notice(['kind:need']) is None, 'PLANTED CONTROL: no task label, nothing to hear'
    with forgefeed.held():
        assert unheard_notice(['task:v1']) is None, 'PLANTED CONTROL: a running hearer hears it'
    forge = StateForge()
    number = forge.add_issue('x')
    monkeypatch.setattr(forgeissuepr, 'client_for', lambda *_a, **_k: forge)
    assert forgeissuepr.issue_and_pr(['issue', 'label', str(number), '--add', 'task:v1'], cwd=tmp_path, env={}) == 0
    assert 'forgefeed start' in capsys.readouterr().err
    argv = ['issue', 'create', '--title', 't', '--kind', 'need', '--label', 'task:v1']
    assert forgeissuepr.issue_and_pr(argv, cwd=tmp_path, env={}) == 0
    assert 'forgefeed start' in capsys.readouterr().err


def test_task_pending_takes_its_slug_and_an_empty_queue_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    """v1 #2 (e): ``task-pending v1-migration`` printed only the usage line -- the verb matched one word."""
    assert forgefeed.main(['task-pending', 'v1']) == 0
    assert 'task v1: no events kept' in capsys.readouterr().out
    _forgefeed_inbox.keep('v1', 'thread changed')
    assert forgefeed.main(['task-pending', 'v1']) == 0
    assert capsys.readouterr().out.strip() == 'thread changed'
    assert forgefeed.main(['task-pending']) == 2, 'PLANTED CONTROL: no slug is refused'
    err = capsys.readouterr().err
    assert 'task-pending <slug>' in err
    assert 'status [<slug>]' in err


def test_the_lock_records_the_interpreter_the_hearer_runs_from() -> None:
    with forgefeed.held():
        held = json.loads(forgefeedstatus.lock_path().read_text(encoding='utf-8'))
    assert held['python']


# --- (d): a forge read that hangs ends inside its budget and names what it measured ---------------------------


@pytest.fixture
def silent_forge() -> Iterator[str]:
    """A forge that accepts the connection and never answers: the 90-120 s hang, compressed."""
    server = socket.socket()
    server.bind(('127.0.0.1', 0))
    server.listen(8)
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        server.settimeout(0.1)
        while not stop.is_set():
            with contextlib.suppress(OSError):
                held.append(server.accept()[0])

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield f'127.0.0.1:{server.getsockname()[1]}'
    finally:
        stop.set()
        thread.join(timeout=5)
        for one in held:
            one.close()
        server.close()


def test_a_hanging_read_ends_inside_its_budget_naming_the_cause(
    silent_forge: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def to_silent(_host: str, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(silent_forge, timeout=timeout)

    def built(_root: Path, **given: Transport) -> Client:
        transport = given['transport']
        return Client(FORGE, 'T', transport=transport, sleep=lambda _s: None)

    monkeypatch.setattr(forgeissuepr, 'client_for', built)
    began = time.monotonic()
    code = forgeissuepr.issue_and_pr(['issue', 'view', '1'], cwd=tmp_path, env={}, transport=to_silent, budget_s=1.0)
    spent = time.monotonic() - began
    err = capsys.readouterr().err
    assert code == 1
    assert spent < 10, f'ended near its 1 s budget, not after three 30 s timeouts ({spent:.1f} s)'
    assert '1 s read budget' in err, err
    assert 'timed out' in err, 'the measured cause, not a bare timeout'


def test_a_read_that_answers_is_untouched_by_the_budget(tmp_path: Path, monkeypatch, capsys) -> None:
    """PLANTED CONTROL beside the hang: an answering forge reads normally under the same budget."""
    forge = StateForge()
    number = forge.add_issue('x')
    monkeypatch.setattr(forgeissuepr, 'client_for', lambda *_a, **_k: forge)
    assert forgeissuepr.issue_and_pr(['issue', 'view', str(number)], cwd=tmp_path, env={}, budget_s=1.0) == 0
    assert f'#{number}' in capsys.readouterr().out


# --- D319 #4: health by name, per session ------------------------------------------------------------------------

NOW = 1_800_000_000.0  # 2027-01-15T08:00:00Z


def _per_session() -> str:
    return '\n'.join(status(None, clients=lambda _f: StateForge(), forges=[], pending=lambda _s: [], now=NOW))


def test_status_says_per_session_whether_it_hears_since_when_why_not_and_the_door() -> None:
    sessionfeed.subscribe('s-on', tasks=('alpha',), at=NOW - 60)
    assert sessionprs.record_pr('s-none', FORGE, 1, branch='pr/x', sha='c' * 40)
    sessionprs.close('s-none', sessionprs.rows('s-none')[f'{FORGE.identity}#1'], 'merged')
    said = _per_session()
    assert 'session s-on: DEAF -- no hearer runs' in said, 'PLANTED CONTROL: subscribed, but nobody hears'
    assert 'forgefeed start' in said
    with forgefeed.held() as mine:
        assert mine
        forgefeed.poll_once(clients=lambda _f: StateForge(), forges=list, now=NOW - 5)
        said = _per_session()
    assert 'session s-on: hears since 2027-01-15T07:59:00Z (tasks alpha)' in said
    assert 'session s-none: DEAF -- subscribed to nothing and no open PR' in said
    assert 'forgefeed subscribe --session s-none task:<slug>' in said


def test_a_session_that_would_start_deaf_says_so_by_name_with_its_door(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(forgefeed, 'ensure', lambda: False)
    payload = json.dumps({'hook_event_name': 'SessionStart', 'session_id': 'sess-deaf1', 'cwd': str(tmp_path)})
    assert forgefeed.main(['session-start'], stdin=io.StringIO(payload)) == 0
    said = capsys.readouterr().out
    assert 'sess-deaf1' in said
    assert 'DEAF' in said
    assert 'forgefeed subscribe' in said, 'the refusal names its door'
    sessionfeed.subscribe('sess-deaf1', tasks=('alpha',))
    with forgefeed.held():
        forgefeed.poll_once(clients=lambda _f: StateForge(), forges=list)
        assert forgefeed.main(['session-start'], stdin=io.StringIO(payload)) == 0
    assert 'DEAF' not in capsys.readouterr().out, 'PLANTED CONTROL: a heard session starts quietly'


# --- live test 2026-11-30: a hearer left running from an OLD environment heard none of the new subscriptions ------


def _held_from(python: Path) -> None:
    """Rewrite the live lock so its holder ran from *python* -- the hearer an older environment started."""
    held: dict[str, object] = json.loads(forgefeedstatus.lock_path().read_text(encoding='utf-8'))
    forgefeedstatus.lock_path().write_text(json.dumps({**held, 'python': str(python)}), encoding='utf-8')


def test_a_hearer_running_other_than_the_declared_tool_env_is_reported_stale_with_its_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _tool_checkout(tmp_path, venv=True)
    monkeypatch.setattr(forgefeedstatus, 'section', lambda name: {'dev-lab': str(tool)} if name == 'repos' else {})
    current = tool.joinpath(*_INTERPRETER)
    with forgefeed.held():
        _held_from(current)
        assert forgefeedstatus.stale() == '', 'PLANTED CONTROL: the current tool environment is not stale'
        assert not any('stale' in cause for cause, _ in forgefeedstatus.deaf('s1', now=time.time()))
        old = tmp_path / 'old-env' / 'python'
        _held_from(old)
        cause = forgefeedstatus.stale()
        assert str(old) in cause
        assert str(current) in cause, 'names both environments'
        said = '\n'.join(status(None, clients=lambda _f: StateForge(), forges=[], pending=lambda _s: []))
        assert 'STALE' in said
        assert 'forgefeed start' in said, 'the door restarts it'
        reasons = forgefeedstatus.deaf('s1', now=time.time())
        assert any('stale' in cause and 'forgefeed start' in door for cause, door in reasons)


def test_start_replaces_a_stale_hearer_and_leaves_a_current_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _tool_checkout(tmp_path, venv=True)
    repos = {'dev-lab': str(tool)}
    monkeypatch.setattr(forgefeedstatus, 'section', lambda name: repos if name == 'repos' else {})
    started: list[Path] = []
    stopped: list[int] = []
    monkeypatch.setattr(forgefeed, 'detach_argv', lambda _root, _args, python: started.append(python))
    monkeypatch.setattr(forgefeedstatus, '_stop_hearer', stopped.append)
    with forgefeed.held():
        _held_from(tool.joinpath(*_INTERPRETER))
        assert not forgefeed.ensure(), 'PLANTED CONTROL: a current hearer is left running'
        _held_from(tmp_path / 'old-env' / 'python')
        assert forgefeed.ensure(), 'a stale hearer is replaced'
    assert stopped == [os.getpid()]
    assert [p.resolve() for p in started] == [tool.joinpath(*_INTERPRETER).resolve()]


def test_a_hearer_running_from_a_retired_venv_exits_on_its_own_tick_naming_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """MEASURED 2026-11-30 (v1 #442): a hearer ran from a retired consumer venv while status expected dev-lab's env."""
    tool = _tool_checkout(tmp_path, venv=True)
    monkeypatch.setattr(forgefeedstatus, 'section', lambda name: {'dev-lab': str(tool)} if name == 'repos' else {})
    current = tool.joinpath(*_INTERPRETER)
    retired = tmp_path / 'consumer' / '.venvs' / 'f6259bdae1a4-old' / 'Scripts' / 'python.exe'
    assert forgefeedstatus.foreign_env(str(current)) == '', 'PLANTED CONTROL: the current tool env keeps hearing'
    said = forgefeedstatus.foreign_env(str(retired))
    assert str(retired) in said
    assert str(current) in said
    assert f'{current} -m dev_lab.dev.forgefeed start' in said, 'names the door'
    monkeypatch.setattr(forgefeed.sys, 'executable', str(retired))
    polled: list[int] = []
    monkeypatch.setattr(forgefeed, 'poll_once', lambda **_k: polled.append(1))
    assert forgefeed.run(clients=lambda _f: StateForge(), every_s=0, sleep=lambda _s: None) == forgefeed.YIELDED
    assert polled == [], 'it never polls from the retired venv'
    assert 'forgefeed start' in capsys.readouterr().err


def test_a_hearer_that_leaves_its_environment_starts_the_one_of_the_newer_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-25: the hearer left a superseded environment and the machine heard nothing for 26 minutes."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(forgefeed, 'part', lambda name: tmp_path / 'home' / name)
    started: list[int] = []
    ended = [forgefeed.YIELDED, 1, 0]
    monkeypatch.setattr(forgefeed, '_run_logged', lambda: ended.pop(0))
    monkeypatch.setattr(forgefeed, 'ensure', lambda: started.append(1) or True)
    assert forgefeed.entry(['run']) == forgefeed.YIELDED
    assert started == [1]
    assert [forgefeed.entry(['run']), forgefeed.entry(['run'])] == [1, 0]
    assert started == [1], 'PLANTED CONTROL: a hearer beside another, or an ended one, starts none'

    def refused() -> bool:
        msg = 'no tool environment'
        raise NoStableInterpreter(msg)

    ended.append(forgefeed.YIELDED)
    monkeypatch.setattr(forgefeed, 'ensure', refused)
    assert forgefeed.entry(['run']) == forgefeed.YIELDED
    assert 'no tool environment' in forgefeed.crash_path().read_text(encoding='utf-8'), 'the cause is on record'


def test_status_lists_a_session_subscribed_to_no_task_as_deaf_to_its_task() -> None:
    sessionfeed.subscribe('s-pr', threads=('f/o/r#1',), at=NOW - 60)
    sessionfeed.subscribe('s-task', tasks=('alpha',), at=NOW - 60)
    said = _per_session()
    assert 'session s-pr: DEAF-TO-ITS-TASK' in said
    assert 'forgefeed subscribe --session s-pr task:<slug>' in said
    assert 'session s-task: DEAF-TO-ITS-TASK' not in said, 'PLANTED CONTROL: a session hearing a task'


# --- WS5 2026-12-04: a hearer that stopped ticking read "running" for 3.6 h and `start` said "already running" ------


def _stalled_holder(age_s: float) -> None:
    """Rewrite the live lock as a hearer started *age_s* ago that never beat since, with a 60 s watchdog."""
    held: dict[str, object] = json.loads(forgefeedstatus.lock_path().read_text(encoding='utf-8'))
    body = {**held, 'at': time.time() - age_s, 'stall_s': 60.0}
    forgefeedstatus.lock_path().write_text(json.dumps(body), encoding='utf-8')


def test_a_hearer_past_its_watchdog_reads_stalled_with_the_door_that_replaces_it() -> None:
    with forgefeed.held():
        _stalled_holder(10.0)
        assert forgefeedstatus.stalled(time.time()) == '', 'PLANTED CONTROL: a young hearer is not stalled'
        _stalled_holder(600.0)
        cause = forgefeedstatus.stalled(time.time())
        said = '\n'.join(status(None, clients=lambda _f: StateForge(), forges=[], pending=lambda _s: []))
        reasons = forgefeedstatus.deaf('s1', now=time.time())
    assert 'STALLED' in cause
    assert '60 s' in cause, 'names its watchdog'
    assert 'hearer: STALLED' in said
    assert 'hearer: running' not in said
    assert 'forgefeed start' in said, 'the door'
    assert any('STALLED' in why and 'forgefeed start' in door for why, door in reasons), 'a session hears why'


def test_a_beat_after_the_start_keeps_a_hearer_alive() -> None:
    with forgefeed.held():
        _stalled_holder(600.0)
        forgefeed.poll_once(clients=lambda _f: StateForge(), forges=list)
        assert forgefeedstatus.stalled(time.time()) == ''


def test_start_and_the_session_start_hook_replace_a_stalled_hearer_saying_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _tool_checkout(tmp_path, venv=True)
    monkeypatch.setattr(forgefeedstatus, 'section', lambda name: {'dev-lab': str(tool)} if name == 'repos' else {})
    started: list[Path] = []
    stopped: list[int] = []
    monkeypatch.setattr(forgefeed, 'detach_argv', lambda _root, _args, python: started.append(python))
    monkeypatch.setattr(forgefeedstatus, '_stop_hearer', stopped.append)
    with forgefeed.held():
        _held_from(tool.joinpath(*_INTERPRETER))
        _stalled_holder(10.0)
        assert not forgefeed.ensure(), 'PLANTED CONTROL: a ticking hearer is left running'
        _stalled_holder(600.0)
        payload = json.dumps({'hook_event_name': 'SessionStart', 'cwd': str(tmp_path)})
        assert forgefeed.main(['session-start'], stdin=io.StringIO(payload)) == 0
    assert stopped == [os.getpid()]
    assert len(started) == 1
    said = capsys.readouterr().out
    assert 'STALLED' in said, 'the session sees the stalled hearer'
    assert 'replac' in said


def test_a_kit_that_cannot_import_the_hearer_says_so_with_its_door(tmp_path: Path) -> None:
    from dev_lab.dev.forgefeedstatus import kit_fault  # noqa: PLC0415

    python = Path(sys.executable)
    assert kit_fault(tmp_path, python, 'json') == '', 'PLANTED CONTROL: an importable module is silent'
    said = kit_fault(tmp_path, python, 'lab_commons.no_such_module')
    assert 'KIT-IMPORTS-OR-SAYS-SO' in said
    assert "No module named 'lab_commons.no_such_module'" in said
    assert f'git -C {tmp_path.as_posix()} pull --ff-only' in said
    assert 'dep --sync' in said


def test_ensure_refuses_and_records_a_hearer_its_kit_cannot_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[object] = []
    monkeypatch.setattr(forgefeed, 'current_hearer', lambda: False)
    monkeypatch.setattr(forgefeed, 'stable_python', lambda: (tmp_path, tmp_path / 'python'))
    monkeypatch.setattr(forgefeed, 'kit_fault', lambda *_a: 'KIT-IMPORTS-OR-SAYS-SO: boom. Door: refresh the kit')
    monkeypatch.setattr(forgefeed, 'detach_argv', lambda *a, **_k: started.append(a))
    with pytest.raises(NoStableInterpreter, match='KIT-IMPORTS-OR-SAYS-SO'):
        forgefeed.ensure()
    assert started == []
    assert 'KIT-IMPORTS-OR-SAYS-SO' in forgefeed.crash_path().read_text(encoding='utf-8')

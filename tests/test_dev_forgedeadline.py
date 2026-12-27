"""FORGE-VERB-DEADLINE: a forge verb that never returns is stopped at ONE deadline, naming its phase and the door.

Measured 2026-12-01: ``forge pr create`` ran more than 70 minutes and created nothing. Beside the deadline, the same
report's two other holes are pinned here: a write verb ran outside the forge-wait budget, and ``--body-file -``
waited for ever on a stdin nothing closed. And ``forge pr --help`` names every verb the dispatcher routes.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import textwrap
import threading
import time
from typing import TYPE_CHECKING, NoReturn

import pytest

from dev_lab.dev import _forgecli_args, forgecli, forgedeadline, forgeissuepr, metrics
from dev_lab.dev.forgefailure import BudgetSpent

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forge import Transport

#: A forge verb whose client call NEVER returns: a socket read on a peer that accepts and says nothing.
_NEVER_ANSWERS = textwrap.dedent(
    """
    import http.client, socket, sys
    from dev_lab.dev import forgecli, forgeissuepr

    def planted_client_call(_args):
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        asking = http.client.HTTPConnection(*server.getsockname())
        asking.request('GET', '/pulls')
        asking.getresponse()  # the forge accepted the request and never answers
        return 0

    forgeissuepr.issue_and_pr = planted_client_call
    sys.exit(forgecli.main(['pr', 'create', '--title', 't'], deadline_s=2.0))
    """
)


def test_a_client_call_that_never_returns_ends_in_the_named_refusal_within_the_deadline() -> None:
    began = time.monotonic()
    done = subprocess.run(
        [sys.executable, '-c', _NEVER_ANSWERS],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=120,
    )  # fmt: skip
    took = time.monotonic() - began
    assert done.returncode == 1, done.stderr
    assert done.stderr.startswith(f'{forgedeadline.RULE_ID}: forge pr create ran past its 2 s deadline'), done.stderr
    assert 'phase `network wait`' in done.stderr
    assert 'planted_client_call' in done.stderr, 'the refusal names the function that was waiting'
    assert 'Door:' in done.stderr
    assert took < 60, f'stopped by the deadline, not by the test timeout: {took:.1f} s'


def test_a_verb_that_returns_in_time_is_untouched_and_a_waiting_verb_is_not_judged() -> None:
    """PLANTED CONTROLS: the watcher never fires on a verb that ends, nor on a verb whose work is to wait."""
    stopped: list[int] = []
    assert forgedeadline.bounded(lambda: 7, ['pr', 'list'], deadline_s=30.0, stop=stopped.append) == 7
    resting = threading.Event()

    def slow() -> int:
        return int(resting.wait(0.6))

    assert 'watch' in forgedeadline.WAITS
    assert forgedeadline.bounded(slow, ['watch', 'abc'], deadline_s=0.1, stop=stopped.append) == 0
    assert stopped == []


def test_the_deadline_stops_a_verb_blocked_in_a_lock_and_names_that_phase(capsys: pytest.CaptureFixture[str]) -> None:
    held = threading.Lock()
    held.acquire()
    stopped: list[int] = []

    def stop(code: int) -> None:
        stopped.append(code)
        held.release()  # the test's stand-in for ending the process

    def wait_for_lock() -> int:
        held.acquire()
        return 0

    forgedeadline.bounded(wait_for_lock, ['issue', 'view', '1'], deadline_s=0.2, stop=stop)
    said = capsys.readouterr().err
    assert stopped == [1]
    assert said.startswith(f'{forgedeadline.RULE_ID}: forge issue view ran past its 0.2 s deadline')
    assert 'phase `lock wait`' in said
    assert 'wait_for_lock' in said


def test_a_verb_stopped_in_a_child_process_names_the_command_it_waited_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """v1 2026-12-03: ``forge queue`` stopped twice in phase ``git`` naming only the frame, never which git call.

    The refusal names the child's command line, so the slow read is named rather than guessed, and the door says
    what a slow git read is cleared by.
    """
    stopped: list[int] = []

    def slow_child() -> int:
        subprocess.run([sys.executable, '-c', 'import time; time.sleep(1.5)  # planted-slow-git'], check=False)
        return 0

    forgedeadline.bounded(slow_child, ['queue'], deadline_s=0.2, stop=stopped.append)
    said = capsys.readouterr().err
    assert stopped == [1]
    assert 'phase `git`' in said
    assert 'planted-slow-git' in said, f'the command the verb waited on is named: {said}'
    assert 'slow_child' in said
    assert 'one batched walk' in said, 'the door names the remedy for a per-item git loop'


def test_every_forge_verb_runs_under_the_one_declared_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[list[str], float]] = []

    def bounded(_verb: object, argv: list[str], *, deadline_s: float) -> int:
        seen.append((list(argv), deadline_s))
        return 0

    monkeypatch.setattr(forgedeadline, 'bounded', bounded)
    monkeypatch.setattr(metrics, 'hand_action', lambda *_a, **_k: None)
    for argv in (['pr', 'create'], ['issue', 'list'], ['status', 'list', 'abc'], ['label', 'create']):
        assert forgecli.main(argv) == 0
    assert [deadline for _, deadline in seen] == [forgedeadline.DEADLINE_S] * 4


@pytest.mark.parametrize(
    ('argv', 'budget'),
    [
        (['pr', 'create', '--title', 't', '--head', 'pr/a/b', '--base', 'integrate/main'], 'write'),
        (['pr', 'close', '7', '--reason', 'why'], 'write'),
        (['pr', 'edit', '7', '--append-line', 'x'], 'write'),
        (['issue', 'comment', '7', '--body', 'x'], 'write'),
        (['issue', 'close', '7'], 'write'),
        (['pr', 'view', '7'], 'read'),
        (['issue', 'view', '7'], 'read'),
    ],
)
def test_every_issue_and_pr_verb_waits_on_the_forge_inside_a_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], budget: str
) -> None:
    """A write was outside the budget: its transport was the bare one. PLANTED CONTROL: a read keeps the read budget."""
    handed: list[Transport] = []

    def refused(_parser: object, _args: object, _root: object, _env: object, transport: Transport) -> str:
        handed.append(transport)
        return 'stop here: the transport is what this test reads'

    monkeypatch.setattr(_forgecli_args, 'refused', refused)
    monkeypatch.setattr(forgeissuepr.walls, 'refused_text', lambda *_a, **_k: None)

    def bare(_host: str, _timeout: float) -> NoReturn:
        msg = 'a connection was opened past the budget'
        raise AssertionError(msg)

    budgets = {'read': 0.0, 'write': 5.0} if budget == 'read' else {'read': 5.0, 'write': 0.0}
    code = forgeissuepr.issue_and_pr(
        argv, cwd=tmp_path, env={}, transport=bare, budget_s=budgets['read'], write_budget_s=budgets['write']
    )
    assert code == 1
    (transport,) = handed
    assert transport is not bare
    with pytest.raises(BudgetSpent, match=f'forge {argv[0]} {argv[1]} spent its 0 s'):
        transport('forge.example', 30.0)


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_a_body_from_stdin_refuses_by_name_on_a_terminal_and_on_a_stdin_that_never_ends() -> None:
    with pytest.raises(TimeoutError, match='stdin is a terminal') as terminal:
        _forgecli_args.stdin_bytes(_Terminal())
    assert '--body-file <path>' in str(terminal.value), 'the refusal names its door'
    reading, writing = os.pipe()  # a stdin nothing closes: the write end stays open, as a background shell leaves it
    began = time.monotonic()
    with os.fdopen(reading, encoding='utf-8') as open_for_ever:
        try:
            with pytest.raises(TimeoutError, match=r'did not reach its end within 0\.2 s') as waited:
                _forgecli_args.stdin_bytes(open_for_ever, wait_s=0.2)
        finally:
            os.close(writing)  # lets the abandoned reader end before the stream closes
    assert time.monotonic() - began < 10
    assert '--body-file <path>' in str(waited.value)


def test_a_piped_body_arrives_whole() -> None:
    """PLANTED CONTROL: a stdin that ends is read to its end, every byte."""
    piped = io.TextIOWrapper(io.BytesIO('héllo — body\n'.encode()), encoding='utf-8')
    assert _forgecli_args.stdin_bytes(piped).decode('utf-8') == 'héllo — body\n'


def test_pr_help_names_every_verb_the_dispatcher_routes(capsys: pytest.CaptureFixture[str]) -> None:
    """ONE table: every verb routed -- by a door module or by the parser -- has a row, and every row is routed."""
    with pytest.raises(SystemExit) as done:
        _forgecli_args.parser().parse_args(['pr', '--help'])
    assert done.value.code == 0
    said = capsys.readouterr().out
    assert set(forgecli.PR_VERBS) <= set(_forgecli_args.PR_MEANINGS), 'a door-owned verb with no row'
    for verb, meaning in _forgecli_args.PR_MEANINGS.items():
        assert f'{verb:<17} {meaning}' in said, f'pr --help does not name {verb}'
        if verb not in forgecli.PR_VERBS:
            with pytest.raises(SystemExit) as parsed:
                _forgecli_args.parser().parse_args(['pr', verb, '--help'])
            assert parsed.value.code == 0, f'{verb} has a row and no route'
    capsys.readouterr()
    with pytest.raises(SystemExit) as unknown:
        _forgecli_args.parser().parse_args(['pr', 'undraft', '--help'])
    assert unknown.value.code != 0, 'PLANTED CONTROL: the parser does refuse a verb it does not know'
    assert {'draft', 'ready'} <= set(forgecli.PR_VERBS), 'the door from ready back to draft is a verb'


def test_an_unknown_pr_verb_is_answered_with_every_verb_and_its_meaning(capsys: pytest.CaptureFixture[str]) -> None:
    assert forgecli.main(['pr', 'undraft', '5']) == 2
    said = capsys.readouterr().err
    assert '[forge] pr undraft is not a verb' in said
    for verb, meaning in _forgecli_args.PR_MEANINGS.items():
        assert f'{verb:<17} {meaning}' in said
    assert _forgecli_args.unknown_pr_verb(['draft']) is None, 'PLANTED CONTROL: a real verb is not refused'


def test_pr_comment_is_refused_naming_issue_comment_as_its_door(capsys: pytest.CaptureFixture[str]) -> None:
    assert forgecli.main(['pr', 'comment', '5', '--body', 'x']) == 2
    said = capsys.readouterr().err
    assert '[forge] pr comment is not a verb' in said
    assert 'Door: python -m dev_lab.dev.forge issue comment N --body B' in said
    assert 'Door:' not in (_forgecli_args.unknown_pr_verb(['undraft']) or ''), 'PLANTED CONTROL: no door invented'


def test_a_stdlib_frame_is_never_named_whichever_spelling_of_the_stdlib_it_carries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """dev-lab CI tests/base@macos: a venv's sysconfig stdlib and the loaded ``socket.py`` differ by a symlink."""
    link, real = '/venv/lib/python3', '/uv/python/lib/python3'
    monkeypatch.setattr(forgedeadline.os.path, 'realpath', lambda path: path.replace(link, real))
    monkeypatch.setattr(forgedeadline, '_STDLIB', forgedeadline.stdlib_roots(link))
    assert not forgedeadline._ours(f'{real}/socket.py'), 'the resolved spelling of the stdlib is the stdlib too'
    assert forgedeadline._ours('/work/verb/planted.py'), 'PLANTED CONTROL: the verb is still ours'

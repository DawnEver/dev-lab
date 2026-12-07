"""THE WORK QUEUE (PROPOSED): a task's ordered backlog, the ``next`` door, the Stop gate and the week-of-work check.

conftest gives each test its own machine home, so the ledger planted here is ``<tmp>/repos/tasks``.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import task, taskbacklog
from dev_lab.dev._task_io import TaskRefused


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's1'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    root = plant_ledger()
    open_task(root, 'toolchain')
    return root


def _cli(*argv: str, cwd: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = task.main(list(argv), cwd=cwd)
    said = capsys.readouterr()
    return code, said.out + said.err


def test_next_claims_items_in_order_and_done_retires_them(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    assert _cli('backlog', 'add', 'first', '--source', '#12', '--estimate', '2d', cwd=work, capsys=capsys)[0] == 0
    assert _cli('backlog', 'add', 'second', '--source', 'D4', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 0
    assert 'B1' in said
    assert 'first' in said
    assert 'B2' not in _cli('next', cwd=work, capsys=capsys)[1], 'an unfinished claim is handed back, not doubled'
    assert _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)[0] == 0
    assert 'B2' in _cli('next', cwd=work, capsys=capsys)[1]
    items = taskbacklog.items(ledger, 'toolchain')
    assert [(i.id, i.state) for i in items] == [('B1', 'done'), ('B2', 'claimed:s1')]


def test_next_on_an_empty_backlog_names_the_door(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del ledger
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'backlog add' in said


def test_a_bad_estimate_is_refused(ledger: Path) -> None:
    with pytest.raises(TaskRefused, match='estimate'):
        taskbacklog.add(ledger, 'toolchain', 'x', source='#1', estimate='soon')


def test_check_names_every_task_under_a_week(ledger: Path) -> None:
    open_task(ledger, 'full')
    taskbacklog.add(ledger, 'full', 'big', source='#1', estimate='5d')
    taskbacklog.add(ledger, 'toolchain', 'small', source='#2', estimate='1.5d')
    said = taskbacklog.check(ledger)
    assert 'toolchain' in said
    assert '1.5 d' in said
    assert 'full' not in said


def _stop(payload: dict[str, object]) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert taskbacklog.main(['stop'], stdin=io.StringIO(json.dumps(payload))) == 0
    return out.getvalue()


def test_stop_blocks_once_while_unclaimed_work_remains(ledger: Path, tmp_path: Path) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    assert _stop({'cwd': str(work)}) == '', 'an empty backlog never holds a stop'
    taskbacklog.add(ledger, 'toolchain', 'wire the gate', source='#7', estimate='1d')
    held = json.loads(_stop({'cwd': str(work)}))
    assert held['decision'] == 'block'
    assert 'work remains: B1 wire the gate' in held['reason']
    assert 'door: python -m dev_lab.dev.task next' in held['reason']
    assert _stop({'cwd': str(work), 'stop_hook_active': True}) == '', 'once per turn: never a loop'
    other = on_branch(tmp_path / 'o', 'main')
    assert _stop({'cwd': str(other)}) == '', 'scoped to the task the branch names'


def test_reopen_restores_a_done_item_and_journals_why(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _cli('backlog', 'add', 'first', '--source', '#12', '--estimate', '2d', cwd=work, capsys=capsys)
    _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)
    code, said = _cli('backlog', 'reopen', 'B1', '--reason', 'verdict FAIL on its head', cwd=work, capsys=capsys)
    assert code == 0, said
    assert [(i.id, i.state) for i in taskbacklog.items(ledger, 'toolchain')] == [('B1', 'open')]
    journal = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    assert 'B1 reopened: verdict FAIL on its head' in journal


def test_reopen_refuses_without_a_reason_or_on_an_open_item(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _cli('backlog', 'add', 'first', '--source', '#12', '--estimate', '2d', cwd=work, capsys=capsys)
    assert _cli('backlog', 'reopen', 'B1', cwd=work, capsys=capsys)[0] != 0
    with pytest.raises(TaskRefused, match='not done'):
        taskbacklog.reopen(ledger, 'toolchain', 'B1', reason='why')

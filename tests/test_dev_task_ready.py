"""``task next`` serves only READY items and alarms a starving seat (D586 M2, M3).

conftest gives each test its own machine home, so the ledger planted here is ``<tmp>/repos/tasks``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import task, taskasks, taskbacklog


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's1'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(task.taskpublish, 'refresh', lambda _root: None)
    root = plant_ledger()
    open_task(root, 'toolchain', extra='seat: G-1\n')
    return root


def _next(cwd: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str]:
    code = task.main(['--task', 'toolchain', 'next', *extra], cwd=cwd)
    said = capsys.readouterr()
    return code, said.out + said.err


def _fill(root: Path, n: int) -> None:
    for i in range(n):
        taskbacklog.add(root, 'toolchain', f'item {i}', source='#1', estimate='1d')


def test_next_skips_an_item_waiting_on_a_user_receipt(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(ledger, 2)
    taskasks.ask(
        'toolchain',
        'may B1 change the schema?',
        kind='frozen-receipt',
        options=['yes', 'no'],
        recommend='a',
        blocks=['B1'],
    )
    code, said = _next(on_branch(tmp_path / 'w', 'pr/toolchain/x'), capsys)
    assert code == 0, said
    assert 'B2' in said.split('(from toolchain')[1]
    assert 'skipped B1: waiting on a user receipt (toolchain:Q1)' in said


def test_a_live_ruling_holds_the_items_it_blocks_until_another_supersedes_it(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(ledger, 2)
    task.decide('toolchain', 'B1 waits for the winding model', blocks=['B1'])
    lane = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    said = _next(lane, capsys)[1]
    assert 'skipped B1: waiting on the ruling toolchain:D1 (until one supersedes it)' in said
    assert 'B2' in said.split('(from toolchain')[1]
    task.decide('toolchain', 'B1 may start', supersedes=['D1'])
    assert 'skipped B1' not in _next(lane, capsys)[1]
    with pytest.raises(task.TaskRefused, match=r'no backlog item.*--blocks B<n>'):
        task.decide('toolchain', 'x', blocks=['the winding'])


def test_a_proposed_item_waits_on_a_user_receipt(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskbacklog.add(ledger, 'toolchain', 'new verb task foo (PROPOSED)', source='#1', estimate='1d')
    code, said = _next(on_branch(tmp_path / 'w', 'pr/toolchain/x'), capsys)
    assert code == 1
    assert 'waiting on a user receipt' in said
    assert 'task asks' in said, 'the refusal names its door'


def test_a_seat_with_fewer_than_five_ready_items_is_alarmed(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(ledger, 3)
    said = _next(on_branch(tmp_path / 'w', 'pr/toolchain/x'), capsys)[1]
    assert 'ALARM: seat G-1 holds 2 ready items after this one (fewer than 5, D586 M2)' in said
    assert 'backlog add' in said


def test_a_seat_with_five_ready_items_is_not_alarmed(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(ledger, 6)
    assert 'ALARM' not in _next(on_branch(tmp_path / 'w', 'pr/toolchain/x'), capsys)[1]


def test_a_seat_holding_no_task_in_the_ledger_is_alarmed(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(ledger, 6)
    said = _next(on_branch(tmp_path / 'w', 'pr/toolchain/x'), capsys, '--seat', 'Z-9')[1]
    assert 'ALARM: seat Z-9 holds no task in the ledger (D586 M3)' in said
    assert 'task seat <slug> Z-9' in said, 'the alarm names the door that gives the seat a task'


def test_a_seat_holding_a_task_is_not_alarmed_for_it(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(ledger, 6)
    assert 'holds no task' not in _next(on_branch(tmp_path / 'w', 'pr/toolchain/x'), capsys, '--seat', 'G-1')[1]

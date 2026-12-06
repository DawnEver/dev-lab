"""THE WORK QUEUE (PROPOSED): a task's ordered backlog, the ``next`` door, the Stop gate and the week-of-work check.

conftest gives each test its own machine home, so the ledger planted here is ``<tmp>/repos/tasks``.
"""

from __future__ import annotations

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
    assert taskbacklog.main(['stop'], stdin=io.StringIO(json.dumps(payload)), out=out) == 0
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


def _weak_here(monkeypatch: pytest.MonkeyPatch, cores: int) -> None:
    from dev_lab.dev import _task_record  # noqa: PLC0415 -- the seam the weak-seat rule reads

    monkeypatch.setattr(taskbacklog, 'section', lambda _name: {'host': 'boxc'})
    monkeypatch.setattr(_task_record, 'host_dev', lambda _m: {'resources': {'cores': cores}})


def test_next_on_a_weak_host_skips_heavy_items_and_refuses_when_only_heavy_remain(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """User ruling 2026-12-06: a host of fewer than 8 declared cores takes no native build, long solve or JMAG item.

    PLANTED CONTROL: a strong host claims the heavy item first.
    """
    del ledger
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    assert _cli('backlog', 'add', 'JMAG sweep', '--source', '#1', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    assert _cli('backlog', 'add', 'docs', '--source', '#2', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    _weak_here(monkeypatch, 4)
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert (code, 'B2' in said) == (0, True), said
    assert _cli('backlog', 'done', 'B2', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'weak host (4 cores < 8)' in said
    assert 'reassign to a strong host' in said
    _weak_here(monkeypatch, 16)
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert (code, 'B1' in said) == (0, True), said

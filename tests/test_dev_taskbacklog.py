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


def test_next_defer_skips_the_named_item_journals_why_and_shows_in_backlog(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """c164023: a seat that cannot take the top item defers it through ``next`` and is handed the next one."""
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    for title in ('first', 'second', 'third'):
        _cli('backlog', 'add', title, '--source', '#12', '--estimate', '1d', cwd=work, capsys=capsys)
    code, said = _cli('next', '--defer', 'B1', '--reason', 'needs a Linux box', cwd=work, capsys=capsys)
    assert code == 0, said
    assert 'B2' in said
    assert [(i.id, i.state) for i in taskbacklog.items(ledger, 'toolchain')][:2] == [
        ('B1', 'open'),
        ('B2', 'claimed:s1'),
    ]
    journal = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    assert 'B1 deferred by session s1' in journal
    assert 'needs a Linux box' in journal
    listing = _cli('backlog', cwd=work, capsys=capsys)[1]
    assert 'B1 open' in listing
    assert 'deferred by s1: needs a Linux box' in listing


def test_defer_releases_the_held_claim_and_lives_until_the_item_changes(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    for title in ('first', 'second'):
        _cli('backlog', 'add', title, '--source', '#12', '--estimate', '1d', cwd=work, capsys=capsys)
    assert 'B1' in _cli('next', cwd=work, capsys=capsys)[1]
    assert 'B2' in _cli('next', '--defer', 'B1', cwd=work, capsys=capsys)[1], 'a held claim is released by defer'
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'open'
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 's2')
    assert 'B1' in _cli('next', cwd=work, capsys=capsys)[1], 'a deferral is the deferring seat only'
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 's1')
    _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)
    _cli('backlog', 'done', 'B2', cwd=work, capsys=capsys)
    _cli('backlog', 'reopen', 'B1', '--reason', 'verdict FAIL', cwd=work, capsys=capsys)
    assert 'B1' in _cli('next', cwd=work, capsys=capsys)[1], 'a reopened item is a changed item: the deferral ended'


def test_defer_of_every_open_item_names_the_deferrals_and_the_door(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del ledger
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _cli('backlog', 'add', 'first', '--source', '#12', '--estimate', '1d', cwd=work, capsys=capsys)
    code, said = _cli('next', '--defer', 'B1', '--reason', 'no box', cwd=work, capsys=capsys)
    assert code == 1
    assert 'B1 deferred by s1: no box' in said
    assert 'backlog add' in said
    assert _cli('next', '--defer', 'B9', cwd=work, capsys=capsys)[0] == 1, 'an unknown item is refused'


def _weak_here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dev_lab.dev import hoststrength, native_session  # noqa: PLC0415

    clone = tmp_path / 'hosts-config'
    (clone / 'hosts').mkdir(parents=True)
    (clone / 'hosts' / 'weakhost.toml').write_text('[dev.resources]\ncores = 4\n', encoding='utf-8')
    (clone / 'hosts' / 'stronghost.toml').write_text('[dev.resources]\ncores = 24\n', encoding='utf-8')
    monkeypatch.setattr(hoststrength, 'hosts_clone', lambda: clone)
    monkeypatch.setattr(native_session, 'machine_name', lambda: 'weakhost')


def test_next_on_a_weak_host_skips_heavy_items_and_refuses_when_only_heavy_remain(
    ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'other', extra='seat: stronghost-2\n')
    _weak_here(tmp_path, monkeypatch)
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    for title in ('cargo build the solver', 'fix a docstring'):
        assert _cli('backlog', 'add', title, '--source', '#1', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 0
    assert 'B2' in said, 'the light item was not served past the heavy one'
    assert _cli('backlog', 'done', 'B2', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'weak host' in said
    assert 'B1' in said
    assert 'stronghost-2' in said
    assert [i.state for i in taskbacklog.items(ledger, 'toolchain')] == ['open', 'done']


def test_next_on_a_weak_host_refuses_every_item_of_a_heavy_goal(
    ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'solver', extra='description: "a long solve campaign"\n')
    _weak_here(tmp_path, monkeypatch)
    work = on_branch(tmp_path / 'w', 'pr/solver/x')
    assert _cli('backlog', 'add', 'tidy', '--source', '#1', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'weak host' in said

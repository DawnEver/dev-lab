"""THE WORK QUEUE (PROPOSED): a task's ordered backlog, the ``next`` door, the Stop gate and the week-of-work check.

conftest gives each test its own machine home, so the ledger planted here is ``<tmp>/repos/tasks``.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import _task_assign, task, taskbacklog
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
    assert [(i.id, i.state) for i in items] == [('B1', 'done'), ('B2', 'claimed:toolchain')], 'no seat: the task'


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


def test_stop_is_held_only_by_this_seats_rows(ledger: Path, tmp_path: Path) -> None:
    """A row the ``next`` filter gives another seat never holds this seat's stop; its own row does."""
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'other', extra='seat: s-b\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    taskbacklog.add(ledger, 'toolchain', 's-b (owner): standing review queue', source='#9', estimate='1d')
    assert _stop({'cwd': str(work)}) == '', "another seat's row never holds this stop"
    taskbacklog.add(ledger, 'toolchain', 'wire the gate', source='#7', estimate='1d')
    held = json.loads(_stop({'cwd': str(work)}))
    assert 'work remains: B2 wire the gate' in held['reason'], "this seat's own row holds it"


def _journal(ledger: Path, slug: str, *lines: str) -> None:
    (ledger / slug / 'JOURNAL.md').write_text(''.join(f'- 2026-12-01 {line}\n' for line in lines), encoding='utf-8')


def test_next_on_an_empty_backlog_serves_the_seats_open_items_in_order(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'sibling', extra='seat: s-a\n')
    _journal(ledger, 'toolchain', 'O1 open: gone', 'O2 open: second', 'O1 closed: done')
    _journal(ledger, 'sibling', 'O1 open: theirs')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 0
    assert 'from toolchain O2' in said
    assert 'second' in said
    assert 'from toolchain O2' in _cli('next', cwd=work, capsys=capsys)[1], 'the unfinished claim is handed back'
    assert _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert 'from sibling O1' in said, "the seat's other task is served after its own"
    assert [(i.state, i.source) for i in taskbacklog.items(ledger, 'sibling')] == [('claimed:s-a', 'O1')]


def test_next_with_nothing_for_this_seat_counts_other_seats_and_names_the_doors(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'other', extra='seat: s-b\n')
    _journal(ledger, 'other', 'O1 open: x', 'O2 open: y')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'no open item for seat s-a' in said
    assert '2 open item(s) for other seats: s-b (2)' in said
    assert 'task backlog add "<title>" --task toolchain --source' in said
    assert 'task backlog --task toolchain' in said


def _maps(work: Path, text: str) -> None:
    """Plant *text* as ``migration/maps/m.toml`` at the tip of the checkout's registered ``origin/line/x`` (D82)."""
    (work / 'migration' / 'maps').mkdir(parents=True)
    (work / 'migration' / 'maps' / 'm.toml').write_text(text, encoding='utf-8')
    (work / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "line/x"\n', encoding='utf-8')
    for args in (['add', 'migration'], ['commit', '-qm', 'maps'], ['update-ref', 'refs/remotes/origin/line/x', 'HEAD']):
        subprocess.run([shutil.which('git') or 'git', *args], cwd=work, check=True, capture_output=True)


def test_next_serves_the_open_map_rows_the_seats_tasks_own_after_their_items(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'toolchain', extra='seat: s-a\nmodules: [src/a]\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _maps(work, '[[item]]\nid = "X-1"\nowner = "other"\nstatus = "open"\n'
                '[[item]]\nid = "X-2"\nowner = "src/a/b"\nstatus = "landed"\n'
                '[[item]]\nid = "X-3"\nowner = "toolchain"\nstatus = "open"\ncapability = "by slug"\n'
                '[[item]]\nid = "X-4"\nowner = "src/a/b"\nstatus = "open"\ncapability = "by module"\n')  # fmt: skip
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 0
    assert 'from toolchain X-3' in said
    assert 'by slug' in said
    assert _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)[0] == 0
    assert 'from toolchain X-4' in _cli('next', cwd=work, capsys=capsys)[1]
    assert _cli('backlog', 'done', 'B2', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'X-1' not in said
    assert 'no open item for seat s-a' in said


def test_a_ledger_copy_it_cannot_refresh_is_named_before_the_refusal(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del ledger
    monkeypatch.setattr(task.taskpublish, 'refresh', lambda _root: '[task] the tasks ledger is 3 commits behind')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert said.index('3 commits behind') < said.index('no open item')
    assert '3 commits behind' in _cli('backlog', cwd=work, capsys=capsys)[1]


def test_next_skips_a_task_whose_seat_is_another_and_refuses_naming_the_skipped(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'toolchain', extra='seat: G-1\n')
    taskbacklog.add(ledger, 'toolchain', 'harmonic-map engine', source='#705', estimate='3d')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    code, said = _cli('--task', 'toolchain', 'next', '--seat', 'G-2', cwd=work, capsys=capsys)
    assert code == 1
    assert 'skipped as assigned to another seat: B1 (G-1)' in said
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'open', 'G-1 keeps its item'


def test_next_skips_an_item_whose_text_names_another_seat_and_says_so(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'other', extra='seat: S-1\n')
    taskbacklog.add(ledger, 'toolchain', 'O8 meshio -- S-1 for the integrator', source='#705', estimate='3d')
    taskbacklog.add(ledger, 'toolchain', 'free work', source='#706', estimate='1d')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    code, said = _cli('--task', 'toolchain', 'next', '--seat', 'S-2', cwd=work, capsys=capsys)
    assert code == 0
    assert 'skipped B1: assigned to S-1' in said
    assert 'B2' in said
    assert 'free work' in said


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
        _task_assign.reopen(ledger, 'toolchain', 'B1', reason='why')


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
        ('B2', 'claimed:toolchain'),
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
    assert 'B2' in _cli('next', cwd=work, capsys=capsys)[1], "D164: the seat's claim is continued by its next session"
    _cli('backlog', 'done', 'B2', cwd=work, capsys=capsys)
    assert 'B1' in _cli('next', cwd=work, capsys=capsys)[1], 'a deferral binds the deferring session only'
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 's1')
    _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)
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


def test_a_claim_binds_to_the_seat_so_its_next_session_continues_it(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """D164: session A of seat S claims; session B of S continues it with no release; seat T never takes it."""
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'other', extra='seat: s-b\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    for title in ('first', 'second'):
        _cli('backlog', 'add', title, '--source', '#12', '--estimate', '1d', cwd=work, capsys=capsys)
    assert 'B1' in _cli('next', cwd=work, capsys=capsys)[1]
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'claimed:s-a'
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'sB')
    said = _cli('next', cwd=work, capsys=capsys)[1]
    assert 'B1' in said, said
    assert 'B2' not in said, 'the claim is continued, not doubled'
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'sT')
    said = _cli('--task', 'toolchain', 'next', '--seat', 's-b', cwd=work, capsys=capsys)[1]
    assert 'B1' not in said, "another seat's claim is never taken"
    assert [i.state for i in taskbacklog.items(ledger, 'toolchain')] == ['claimed:s-a', 'open']


def test_migrate_claims_rewrites_session_keyed_rows_to_their_seat_and_names_the_undetermined(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'other', extra='seat: s-b\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    lines = [
        '- B1 claimed:3f2a-uuid 1d #1 -- first',
        '- B2 claimed:s-a 1d #2 -- second',
        '- B3 claimed:mixed 1d #3 -- x',
    ]
    (ledger / 'toolchain' / 'BACKLOG.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (ledger / 'other' / 'BACKLOG.md').write_text('- B1 claimed:mixed 1d #4 -- y\n', encoding='utf-8')
    code, said = _cli('backlog', '--migrate-claims', '--dry-run', cwd=work, capsys=capsys)
    assert code == 0, said
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'claimed:3f2a-uuid', 'a dry run writes nothing'
    code, said = _cli('backlog', '--migrate-claims', cwd=work, capsys=capsys)
    assert code == 0, said
    assert [i.state for i in taskbacklog.items(ledger, 'toolchain')] == ['claimed:s-a', 'claimed:s-a', 'claimed:mixed']
    assert 'toolchain B1 claimed:3f2a-uuid -> claimed:s-a' in said
    assert 'session mixed' in said, 'a session whose seat is ambiguous is left and named'


def _light_here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dev_lab.dev import hostclass, native_session  # noqa: PLC0415

    clone = tmp_path / 'hosts-config'
    (clone / 'hosts').mkdir(parents=True)
    (clone / 'hosts' / 'lighthost.toml').write_text('[dev.resources]\ncores = 4\n', encoding='utf-8')
    (clone / 'hosts' / 'stronghost.toml').write_text('[dev.resources]\ncores = 24\n', encoding='utf-8')
    monkeypatch.setattr(hostclass, 'hosts_clone', lambda: clone)
    monkeypatch.setattr(native_session, 'machine_name', lambda: 'lighthost')


def test_next_on_a_light_host_skips_heavy_items_and_refuses_when_only_heavy_remain(
    ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'other', extra='seat: stronghost-2\n')
    _light_here(tmp_path, monkeypatch)
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    for title in ('cargo build the solver', 'fix a docstring'):
        assert _cli('backlog', 'add', title, '--source', '#1', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 0
    assert 'B2' in said, 'the light item was not served past the heavy one'
    assert _cli('backlog', 'done', 'B2', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'light host' in said
    assert 'B1' in said
    assert 'stronghost-2' in said
    assert [i.state for i in taskbacklog.items(ledger, 'toolchain')] == ['open', 'done']


def test_next_on_a_light_host_refuses_every_item_of_a_heavy_goal(
    ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'solver', extra='description: "a long solve campaign"\n')
    _light_here(tmp_path, monkeypatch)
    work = on_branch(tmp_path / 'w', 'pr/solver/x')
    assert _cli('backlog', 'add', 'tidy', '--source', '#1', '--estimate', '1d', cwd=work, capsys=capsys)[0] == 0
    code, said = _cli('next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'light host' in said


def _claimed_b1(ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    open_task(ledger, 'other', extra='seat: S-2\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _cli('backlog', 'add', 'first', '--source', '#12', '--estimate', '1d', cwd=work, capsys=capsys)
    _cli('next', cwd=work, capsys=capsys)
    return work


def test_claim_rekeys_one_claimed_row_to_a_seat(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """D164 follow-up: the integrator re-keys a claimed row to a known seat in one ledger commit."""
    monkeypatch.setattr(_task_assign, 'roles', lambda: frozenset({_task_assign.INTEGRATOR}))
    work = _claimed_b1(ledger, tmp_path, capsys)
    code, said = _cli('backlog', 'claim', 'B1', '--seat', 'S-2', cwd=work, capsys=capsys)
    assert code == 0, said
    assert 'toolchain B1 claimed:toolchain -> claimed:S-2' in said
    assert [(i.id, i.state) for i in taskbacklog.items(ledger, 'toolchain')] == [('B1', 'claimed:S-2')]
    git = shutil.which('git') or 'git'
    log = subprocess.run([git, '-C', str(ledger), 'log', '-1', '--format=%s'], capture_output=True, text=True,
                         encoding='utf-8', check=True).stdout.strip()  # fmt: skip
    assert log == 'chore(tasks): toolchain B1 claimed by S-2 (D164)'


def test_claim_refuses_a_non_integrator(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_task_assign, 'roles', frozenset)
    _claimed_b1(ledger, tmp_path, capsys)
    with pytest.raises(TaskRefused, match='integrator alone'):
        _task_assign.rekey(ledger, 'toolchain', 'B1', 'S-2')
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'claimed:toolchain'


def test_claim_refuses_an_unknown_seat(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_task_assign, 'roles', lambda: frozenset({_task_assign.INTEGRATOR}))
    _claimed_b1(ledger, tmp_path, capsys)
    with pytest.raises(TaskRefused, match='no known seat'):
        _task_assign.rekey(ledger, 'toolchain', 'B1', 'S-9')


def test_claim_refuses_a_closed_or_missing_row(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_task_assign, 'roles', lambda: frozenset({_task_assign.INTEGRATOR}))
    work = _claimed_b1(ledger, tmp_path, capsys)
    _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)
    with pytest.raises(TaskRefused, match='not claimed'):
        _task_assign.rekey(ledger, 'toolchain', 'B1', 'S-2')
    with pytest.raises(TaskRefused, match='no item B7'):
        _task_assign.rekey(ledger, 'toolchain', 'B7', 'S-2')


def test_next_with_task_claims_only_from_that_tasks_backlog(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--task X`` scopes ``next`` to X's own backlog, in X's order; the seat's other tasks wait."""
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'sibling', extra='seat: s-a\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _cli('--task', 'sibling', 'backlog', 'add', 'foreign', '--source', '#1', '--estimate', '1d', cwd=work,
         capsys=capsys)  # fmt: skip
    _cli('--task', 'sibling', 'next', cwd=work, capsys=capsys)  # the seat now holds a claim in sibling
    _cli('backlog', 'add', 'own', '--source', '#2', '--estimate', '1d', cwd=work, capsys=capsys)
    code, said = _cli('--task', 'toolchain', 'next', cwd=work, capsys=capsys)
    assert code == 0, said
    assert 'from toolchain #2' in said, said
    assert 'foreign' not in said
    assert [i.state for i in taskbacklog.items(ledger, 'sibling')] == ['claimed:s-a'], 'the foreign claim waits'
    _cli('backlog', 'done', 'B1', cwd=work, capsys=capsys)
    said = _cli('next', cwd=work, capsys=capsys)[1]
    assert 'from sibling #1' in said, 'without --task the seat-wide order (its unfinished claims) applies'


def test_next_with_task_and_nothing_open_there_names_the_doors(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'sibling', extra='seat: s-a\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    _cli('--task', 'sibling', 'backlog', 'add', 'foreign', '--source', '#1', '--estimate', '1d', cwd=work,
         capsys=capsys)  # fmt: skip
    code, said = _cli('--task', 'toolchain', 'next', cwd=work, capsys=capsys)
    assert code == 1
    assert 'no open item in the toolchain backlog' in said, said
    assert 'task next (without --task)' in said
    assert 'task backlog --task toolchain' in said
    assert [i.state for i in taskbacklog.items(ledger, 'sibling')] == ['open'], 'no foreign row is claimed'


def test_assign_directs_an_open_row_to_a_seat_whose_next_returns_it_first(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_task_assign, 'roles', lambda: frozenset({_task_assign.INTEGRATOR}))
    open_task(ledger, 'toolchain', extra='seat: s-a\n')
    open_task(ledger, 'other', extra='seat: s-b\n')
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    for title in ('first', 'second', 'third'):
        _cli('backlog', 'add', title, '--source', '#12', '--estimate', '1d', cwd=work, capsys=capsys)
    _cli('--task', 'other', 'backlog', 'add', 'theirs', '--source', '#3', '--estimate', '1d', cwd=work, capsys=capsys)
    code, said = _cli('backlog', 'assign', 'B3', '--seat', 's-b', cwd=work, capsys=capsys)
    assert code == 0, said
    assert 'toolchain B3 open -> claimed:s-b' in said
    assert [i.state for i in taskbacklog.items(ledger, 'toolchain')] == ['open', 'open', 'claimed:s-b']
    journal = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    assert 'B3 assigned to seat s-b by the integrator (session s1)' in journal
    other = on_branch(tmp_path / 'o', 'pr/other/x')
    said = _cli('next', cwd=other, capsys=capsys)[1]
    assert 'from toolchain #12' in said, said
    assert 'third' in said


def test_assign_refuses_a_non_integrator_naming_the_door(ledger: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_task_assign, 'roles', frozenset)
    open_task(ledger, 'other', extra='seat: S-2\n')
    taskbacklog.add(ledger, 'toolchain', 'first', source='#1', estimate='1d')
    with pytest.raises(TaskRefused, match='ask the integrator'):
        _task_assign.assign(ledger, 'toolchain', 'B1', 'S-2')
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'open'


def test_assign_refuses_a_row_not_open(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_task_assign, 'roles', lambda: frozenset({_task_assign.INTEGRATOR}))
    _claimed_b1(ledger, tmp_path, capsys)
    with pytest.raises(TaskRefused, match='backlog claim B1'):
        _task_assign.assign(ledger, 'toolchain', 'B1', 'S-2')
    with pytest.raises(TaskRefused, match='no known seat'):
        _task_assign.assign(ledger, 'toolchain', 'B1', 'S-9')


def _integrator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_task_assign, 'roles', lambda: frozenset({_task_assign.INTEGRATOR}))


def test_move_carries_a_row_to_another_task_and_closes_it_on_the_source(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _integrator(monkeypatch)
    work = _claimed_b1(ledger, tmp_path, capsys)
    taskbacklog.add(ledger, 'other', 'theirs', source='#3', estimate='1d')
    code, said = _cli('backlog', 'move', 'B1', '--to', 'other', cwd=work, capsys=capsys)
    assert code == 0, said
    assert [(i.id, i.state, i.title) for i in taskbacklog.items(ledger, 'toolchain')] == [
        ('B1', 'done', 'first (moved to other#B2)')
    ]
    assert taskbacklog.items(ledger, 'other')[1] == taskbacklog.Item(
        'B2', 'open', 1.0, '#12', 'first (moved from toolchain#B1)'
    )
    assert 'B1 moved to other#B2' in (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    journal = (ledger / 'other' / 'JOURNAL.md').read_text(encoding='utf-8')
    assert 'B2 moved from toolchain#B1' in journal
    assert 'carried from toolchain:' in journal


def test_move_retry_after_a_crash_only_closes_the_source(ledger: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _integrator(monkeypatch)
    open_task(ledger, 'other', extra='seat: S-2\n')
    taskbacklog.add(ledger, 'toolchain', 'first', source='#1', estimate='1d')
    taskbacklog.add(ledger, 'other', 'first (moved from toolchain#B1)', source='#1', estimate='1d')
    _, item = _task_assign.move(ledger, 'toolchain', 'B1', 'other')
    assert item.id == 'B1'
    assert len(taskbacklog.items(ledger, 'other')) == 1
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'done'


def test_move_dry_run_writes_nothing(ledger: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _integrator(monkeypatch)
    open_task(ledger, 'other', extra='seat: S-2\n')
    taskbacklog.add(ledger, 'toolchain', 'first', source='#1', estimate='1d')
    _task_assign.move(ledger, 'toolchain', 'B1', 'other', dry_run=True)
    assert taskbacklog.items(ledger, 'toolchain')[0].state == 'open'
    assert taskbacklog.items(ledger, 'other') == []


def test_move_refuses_with_cause_and_door(ledger: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_task(ledger, 'other', extra='seat: S-2\n')
    taskbacklog.add(ledger, 'toolchain', 'first', source='#1', estimate='1d')
    monkeypatch.setattr(_task_assign, 'roles', frozenset)
    with pytest.raises(TaskRefused, match='ask the integrator'):
        _task_assign.move(ledger, 'toolchain', 'B1', 'other')
    _integrator(monkeypatch)
    with pytest.raises(TaskRefused, match='already sits on toolchain'):
        _task_assign.move(ledger, 'toolchain', 'B1', 'toolchain')
    with pytest.raises(TaskRefused, match='no open task'):
        _task_assign.move(ledger, 'toolchain', 'B1', 'gone')
    with pytest.raises(TaskRefused, match='no item B7'):
        _task_assign.move(ledger, 'toolchain', 'B7', 'other')
    taskbacklog.done(ledger, 'toolchain', 'B1')
    with pytest.raises(TaskRefused, match='only an open or claimed row moves'):
        _task_assign.move(ledger, 'toolchain', 'B1', 'other')
    assert taskbacklog.items(ledger, 'other') == []

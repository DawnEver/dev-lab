"""NEW WORK LANDS ON A MODULE TASK, NAMED EXPLICITLY (dev_lab.dev.taskmodules; D477, D478, D480)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import task, taskclaim, taskmodules
from dev_lab.dev._task_io import TaskRefused

_UMBRELLA = 'umbrella: true\numbrella_features: ["frozen-", "main-red", "ledger-"]\n'


def _ledger(*, marked: bool = True) -> Path:
    tasks = plant_ledger()
    open_task(tasks, 'umbrella', extra=_UMBRELLA if marked else '')
    for slug in ('accuracy', 'cli'):
        open_task(tasks, slug)
    open_task(tasks, 'closed', status='closed')
    return tasks


def test_the_umbrella_marks_itself_and_every_other_open_task_is_a_module() -> None:
    tasks = _ledger()
    assert taskmodules.umbrella_of(tasks) == ('umbrella', ['frozen-', 'main-red', 'ledger-'])
    assert taskmodules.module_tasks(tasks) == ['accuracy', 'cli'], 'a closed task is no module'


def test_a_new_umbrella_head_is_refused_naming_the_module_tasks() -> None:
    tasks = _ledger()
    said = taskmodules.umbrella_refusal(tasks, 'umbrella', 'x')
    assert said is not None
    assert said.endswith('Door: python -m dev_lab.dev.task start <task>/<feature> (open module tasks: accuracy, cli)')


def test_the_umbrella_admits_its_feature_prefixes_and_every_module_task() -> None:
    tasks = _ledger()
    assert taskmodules.umbrella_refusal(tasks, 'umbrella', 'main-red-fix') is None
    assert taskmodules.umbrella_refusal(tasks, 'cli', 'x') is None, 'no seat check: any session works any module'


def test_the_refusal_is_data_unmarked_it_admits_d478() -> None:
    tasks = _ledger(marked=False)
    assert taskmodules.umbrella_of(tasks) is None
    assert taskmodules.umbrella_refusal(tasks, 'umbrella', 'x') is None


def test_the_session_start_line_lists_the_module_tasks_and_the_door() -> None:
    line = taskmodules.start_line(_ledger())
    assert 'python -m dev_lab.dev.task start <task>/<feature> (open module tasks: accuracy, cli)' in line


def test_task_start_names_its_task_and_a_bare_feature_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _ledger()
    claimed: list[str] = []
    monkeypatch.setattr(taskclaim, 'claim', lambda _cwd, target, **_: claimed.append(target) or 'ok')
    assert task.main(['start', 'cli/feat'], cwd=tmp_path) == 0
    assert task.main(['start', 'feat'], cwd=tmp_path) == 1
    assert claimed == ['cli/feat']
    assert 'open module tasks: accuracy, cli' in capsys.readouterr().err


def _owned() -> Path:
    """A ledger whose open tasks carry modules (D506): geometry nests a narrower claim inside models."""
    tasks = plant_ledger()
    open_task(tasks, 'models', extra='seat: seat-a\nmodules: ["src/pkg/models", "rust/crates/models"]\n')
    open_task(tasks, 'geometry', extra='seat: seat-b\nmodules: ["src/pkg/models/geometry"]\n')
    open_task(tasks, 'gone', status='closed', extra='seat: seat-c\nmodules: ["src/pkg/cli"]\n')
    return tasks


def test_a_module_derives_its_task_and_seat_by_the_longest_module_prefix() -> None:
    tasks = _owned()
    assert taskmodules.module_owner(tasks, 'src/pkg/models/geometry/mesh') == taskmodules.Owner(
        'src/pkg/models/geometry', 'geometry', 'seat-b'
    )
    assert taskmodules.module_owner(tasks, 'src/pkg/models/materials').task == 'models'  # type: ignore[union-attr]
    assert taskmodules.module_owner(tasks, 'src/pkg/models') == taskmodules.Owner('src/pkg/models', 'models', 'seat-a')
    assert taskmodules.module_owner(tasks, 'src/pkg/modelsx') is None, 'a prefix is whole path components'
    assert taskmodules.module_owner(tasks, 'src/pkg/cli') is None, 'a closed task carries no module'


def test_a_module_two_open_tasks_claim_is_refused_naming_both() -> None:
    tasks = _owned()
    open_task(tasks, 'rival', extra='modules: ["src/pkg/models"]\n')
    with pytest.raises(TaskRefused, match=r'src/pkg/models is claimed by both models and rival'):
        taskmodules.module_owner(tasks, 'src/pkg/models/x')


def test_check_modules_refuses_a_claim_held_by_another_open_task_and_a_non_path() -> None:
    tasks = _owned()
    assert taskmodules.check_modules(tasks, 'geometry', ['src/pkg/models/geometry', 'src/pkg/new']) == [
        'src/pkg/models/geometry',
        'src/pkg/new',
    ]
    with pytest.raises(TaskRefused, match=r'src/pkg/models is claimed by both models and geometry'):
        taskmodules.check_modules(tasks, 'geometry', ['src/pkg/models'])
    for bad in ('geometry-assembly', '/src/pkg', 'src/../pkg', r'src\pkg', 'src/pkg/', 'src/p kg'):
        with pytest.raises(TaskRefused, match='is no module path'):
            taskmodules.check_modules(tasks, 'geometry', [bad])
    with pytest.raises(TaskRefused, match='names no module'):
        taskmodules.check_modules(tasks, 'geometry', [])


def test_task_backlog_reads_a_consumer_rows_owner_module_to_its_task_and_seat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tasks = _owned()
    (tasks / 'geometry' / 'BACKLOG.md').write_text('- B1 open 1d D7 -- boundary tags\n', encoding='utf-8')
    assert task.main(['backlog', '--module', 'src/pkg/models/geometry/tags'], cwd=tmp_path) == 0
    said = capsys.readouterr().out
    assert 'src/pkg/models/geometry/tags -> module src/pkg/models/geometry -> task geometry -> seat seat-b' in said
    assert '- B1 open 1d D7 -- boundary tags' in said
    assert task.main(['backlog', '--module', 'docs/nowhere'], cwd=tmp_path) == 1
    assert 'no open task carries docs/nowhere' in capsys.readouterr().err


def test_the_session_start_digest_names_the_bound_tasks_rulings_and_the_check_door(tmp_path: Path) -> None:
    """U-RULINGS-MEMORY: a session on ``pr/<task>/...`` starts with its task's standing rulings and the check door."""
    tasks = _ledger()
    (tasks / 'cli' / 'JOURNAL.md').write_text('- 2026-12-03 D7 [standing]: skip routine progress\n', encoding='utf-8')
    checkout = on_branch(tmp_path / 'c', 'pr/cli/feat')
    said = taskmodules.rulings_digest(checkout)
    assert 'D7 (2026-12-03): skip routine progress' in said
    assert 'python -m dev_lab.dev.task rulings <term> --live-only' in said
    assert taskmodules.rulings_digest(on_branch(tmp_path / 'd', 'main')) == ''

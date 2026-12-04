"""NEW WORK LANDS ON A MODULE TASK, NAMED EXPLICITLY (dev_lab.dev.taskmodules; D477, D478, D480)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import task, taskclaim, taskmodules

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


def test_the_session_start_digest_names_the_bound_tasks_rulings_and_the_check_door(tmp_path: Path) -> None:
    """U-RULINGS-MEMORY: a session on ``pr/<task>/...`` starts with its task's standing rulings and the check door."""
    tasks = _ledger()
    (tasks / 'cli' / 'JOURNAL.md').write_text('- 2026-12-03 D7 [standing]: skip routine progress\n', encoding='utf-8')
    checkout = on_branch(tmp_path / 'c', 'pr/cli/feat')
    said = taskmodules.rulings_digest(checkout)
    assert 'D7 (2026-12-03): skip routine progress' in said
    assert 'python -m dev_lab.dev.task rulings <term> --live-only' in said
    assert taskmodules.rulings_digest(on_branch(tmp_path / 'd', 'main')) == ''

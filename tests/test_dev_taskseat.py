"""A SESSION LANDS IN ITS SEAT'S TASK: seat -> task inverts each open task's ``seat`` (dev_lab.dev.taskseat)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskclaim, taskseat
from dev_lab.dev.harness import SEAT_ENV
from dev_lab.dev.taskseat import Seat

_A = Seat('BOX-1', 'BOX')
_B = Seat('BOX-2', 'BOX')
_UNSET = Seat(None, 'BOX')


def _ledger() -> Path:
    tasks = plant_ledger()
    open_task(tasks, 'umbrella', extra='umbrella: true\numbrella_features: ["frozen-", "main-red", "ledger-"]\n')
    open_task(tasks, 'accuracy', extra='seat: BOX-1\n')
    open_task(tasks, 'cli', extra='seat: BOX-2\n')
    open_task(tasks, 'reports', extra='seat: BOX-2\n')
    open_task(tasks, 'elsewhere', extra='seat: OTHER-1\n')
    open_task(tasks, 'closed', status='closed', extra='seat: BOX-1\n')
    return tasks


def test_the_seat_is_a_per_session_name_read_from_its_env_and_never_the_machine() -> None:
    assert taskseat.own_seat({SEAT_ENV: 'BOX-1'}).name == 'BOX-1'
    assert taskseat.own_seat({}).name is None, 'the machine name is never taken for a seat'


def test_the_seat_inverts_the_tasks_seat_field_and_co_seats_hold_several() -> None:
    tasks = _ledger()
    assert taskseat.candidates(tasks, Seat('box-1', 'BOX')) == ['accuracy'], 'a closed task is never a seat task'
    assert taskseat.candidates(tasks, _B) == ['cli', 'reports']
    assert taskseat.candidates(tasks, _UNSET) == ['accuracy', 'cli', 'reports'], "unset: this machine's seats"


def test_start_without_a_slug_resolves_one_task_and_refuses_listing_candidates() -> None:
    tasks = _ledger()
    assert taskseat.resolve(tasks, 'feat', _A) == 'accuracy/feat'
    with pytest.raises(ValueError, match=r'seat BOX-2.s tasks: cli, reports'):
        taskseat.resolve(tasks, 'feat', _B)
    with pytest.raises(ValueError, match=r'tasks seated on BOX-\* \(LAB_SEAT unset\): accuracy, cli, reports'):
        taskseat.resolve(tasks, 'feat', _UNSET)


def test_a_new_umbrella_head_is_refused_naming_the_seats_module_task() -> None:
    tasks = _ledger()
    assert taskseat.umbrella_of(tasks) == (
        'umbrella',
        ['accuracy', 'cli', 'elsewhere', 'reports'],
        ['frozen-', 'main-red', 'ledger-'],
    )
    said = taskseat.umbrella_refusal(tasks, 'umbrella', 'x', _A)
    assert said is not None
    assert said.endswith("Door: python -m dev_lab.dev.task start accuracy/<feature> (seat BOX-1's task)")


def test_the_umbrella_admits_its_features_and_a_child_task_any_seat() -> None:
    tasks = _ledger()
    assert taskseat.umbrella_refusal(tasks, 'umbrella', 'main-red-fix', _A) is None
    assert taskseat.umbrella_refusal(tasks, 'cli', 'x', _A) is None, 'co-seats work any child task'
    plain = plant_ledger()
    open_task(plain, 'umbrella', extra='seat: BOX-1\n')
    assert taskseat.umbrella_of(_ledger()) is not None
    (plain / 'umbrella' / 'TASK.md').write_text('---\nauthority: a1\nstatus: open\n---\n', encoding='utf-8')
    assert taskseat.umbrella_refusal(plain, 'umbrella', 'x', _A) is None, 'no umbrella: true, no umbrella'


def test_the_session_start_line_names_the_task_and_the_door() -> None:
    tasks = _ledger()
    assert 'works task accuracy: python -m dev_lab.dev.task start <feature>' in taskseat.seat_line(tasks, _A)
    assert 'cli, reports' in taskseat.seat_line(tasks, _B)
    assert 'LAB_SEAT unset' in taskseat.seat_line(tasks, _UNSET)


def test_the_task_door_start_resolves_a_bare_feature(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _ledger()
    claimed: list[str] = []
    monkeypatch.setattr(taskseat, 'own_seat', lambda: _A)
    monkeypatch.setattr(taskclaim, 'claim', lambda _cwd, target, **_: claimed.append(target) or 'ok')
    assert task.main(['start', 'feat'], cwd=tmp_path) == 0
    assert task.main(['start', 'cli/feat'], cwd=tmp_path) == 0, "an explicit slug is any seat's"
    assert claimed == ['accuracy/feat', 'cli/feat']
    monkeypatch.setattr(taskseat, 'own_seat', lambda: _UNSET)
    assert task.main(['start', 'feat'], cwd=tmp_path) == 1

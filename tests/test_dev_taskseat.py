"""A SESSION LANDS IN ITS SEAT'S TASK: seat -> task inverts each open task's ``seat`` (dev_lab.dev.taskseat)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskclaim, taskseat


def _ledger() -> Path:
    tasks = plant_ledger()
    open_task(tasks, 'umbrella', extra='umbrella_seats: INT-1\numbrella_features: frozen-, main-red\n')
    open_task(tasks, 'accuracy', extra='seat: SEAT-A\numbrella: umbrella\n')
    open_task(tasks, 'cli', extra='seat: SEAT-B\numbrella: umbrella\n')
    open_task(tasks, 'reports', extra='seat: SEAT-B\numbrella: umbrella\n')
    open_task(tasks, 'closed', status='closed', extra='seat: SEAT-A\numbrella: umbrella\n')
    open_task(tasks, 'toolchain')
    return tasks


def test_the_seat_inverts_the_tasks_seat_field_and_co_seats_hold_several() -> None:
    tasks = _ledger()
    assert taskseat.seat_tasks(tasks, 'seat-a') == ['accuracy'], 'a closed task is never a seat task'
    assert taskseat.seat_tasks(tasks, 'SEAT-B') == ['cli', 'reports']
    assert taskseat.seat_tasks(tasks, 'nobody') == []


def test_start_without_a_slug_resolves_one_task_and_refuses_listing_candidates() -> None:
    tasks = _ledger()
    assert taskseat.resolve(tasks, 'feat', 'SEAT-A') == 'accuracy/feat'
    for seat in ('SEAT-B', 'nobody'):
        with pytest.raises(ValueError, match=r'Door: python -m dev_lab\.dev\.task start <task>/feat') as refused:
            taskseat.resolve(tasks, 'feat', seat)
        assert 'cli (SEAT-B)' in str(refused.value)


def test_a_new_umbrella_head_is_refused_naming_the_seats_module_task() -> None:
    tasks = _ledger()
    said = taskseat.umbrella_refusal(tasks, 'umbrella', 'x', 'SEAT-A')
    assert said is not None
    assert 'accuracy, cli, reports' in said
    assert said.endswith("Door: python -m dev_lab.dev.task start accuracy/<feature> (seat SEAT-A's task: accuracy)")


def test_the_umbrella_admits_its_declared_seats_and_features_and_a_module_task_any_seat() -> None:
    tasks = _ledger()
    assert taskseat.umbrella_refusal(tasks, 'umbrella', 'x', 'int-1') is None
    assert taskseat.umbrella_refusal(tasks, 'umbrella', 'frozen-receipt', 'SEAT-A') is None
    assert taskseat.umbrella_refusal(tasks, 'cli', 'x', 'SEAT-A') is None, 'co-seats work any module task'
    assert taskseat.umbrella_refusal(tasks, 'toolchain', 'x', 'SEAT-A') is None, 'no modules: no umbrella'


def test_the_session_start_line_names_the_task_and_the_door() -> None:
    tasks = _ledger()
    assert 'works task accuracy: python -m dev_lab.dev.task start <feature>' in taskseat.seat_line(tasks, 'SEAT-A')
    assert 'works tasks cli, reports' in taskseat.seat_line(tasks, 'SEAT-B')
    assert 'holds no seated task' in taskseat.seat_line(tasks, 'nobody')


def test_the_task_door_start_resolves_a_bare_feature(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _ledger()
    claimed: list[str] = []
    monkeypatch.setattr(taskseat, 'own_seat', lambda: 'SEAT-A')
    monkeypatch.setattr(taskclaim, 'claim', lambda _cwd, target, **_: claimed.append(target) or 'ok')
    assert task.main(['start', 'feat'], cwd=tmp_path) == 0
    assert task.main(['start', 'cli/feat'], cwd=tmp_path) == 0, "an explicit slug is any seat's"
    assert claimed == ['accuracy/feat', 'cli/feat']
    monkeypatch.setattr(taskseat, 'own_seat', lambda: 'SEAT-B')
    assert task.main(['start', 'feat'], cwd=tmp_path) == 1

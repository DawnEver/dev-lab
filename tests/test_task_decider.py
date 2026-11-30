"""TASK-DECIDER-DECLARED (workflow design section 1, M1): a task naming its deciders refuses any other seat."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskauthority


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    root = plant_ledger()
    open_task(root, 'v1-migration', extra='deciders: HUB\nqueue: 13\n')
    return root


def test_decide_from_undeclared_seat_is_refused_naming_the_door(ledger: Path) -> None:
    """PLANTED: TASK.md declares deciders HUB; the caller is G."""
    with pytest.raises(taskauthority.AuthorityRefused) as refused:
        task.decide('v1-migration', 'a ruling', subjects=('x',), new_subject=True, seat=('G', 'ana@G'))
    said = str(refused.value)
    assert 'v1-migration decisions are recorded by the declared decider seat (HUB); you are G' in said
    assert 'Door: post the question on #13 with python -m dev_lab.dev.forge issue comment 13' in said
    assert 'PROPOSED (D266, D267)' in said
    assert not (ledger / 'v1-migration' / 'JOURNAL.md').exists()


def test_the_declared_seat_decides_by_machine_or_login_at_machine(ledger: Path) -> None:
    assert ': a ruling' in task.decide(
        'v1-migration', 'a ruling', subjects=('x',), new_subject=True, seat=('hub', 'bob@hub')
    )
    (ledger / 'v1-migration' / 'TASK.md').write_text('---\nstatus: open\ndeciders: bob@HUB\n---\n', encoding='utf-8')
    assert ' D2 [' in task.decide('v1-migration', 'again', subjects=('x',), cites=('D1',), seat=('HUB', 'bob@HUB'))
    with pytest.raises(taskauthority.AuthorityRefused):
        task.decide('v1-migration', 'x', subjects=('x',), cites=('D1',), seat=('HUB', 'eve@HUB'))


@pytest.mark.usefixtures('ledger')
def test_a_log_line_is_no_decision_and_needs_no_seat() -> None:
    assert ' progress: note' in task.append('v1-migration', 'log', 'note', seat=('G', 'ana@G'))

"""A task's integration head: the head of its ONE open PR into the integration branch (PROPOSED)."""

from __future__ import annotations

import pytest

from dev_lab.dev import taskhead
from dev_lab.dev.forgework import PullRequest

_BASE = 'integrate/main'


def _pull(head: str, state: str = 'open', number: int = 1, base: str = _BASE) -> PullRequest:
    return PullRequest(number=number, title='t', state=state, body='', url='u', author='a', head=head, base=base)


def _never(_head: str) -> bool:
    return False


@pytest.mark.parametrize(
    ('branch', 'task'),
    [('pr/t/integration', 't'), ('pr/t/integration-2', 't'), ('pr/t/feature', None), ('pr/t/integration-0', None)],
)
def test_task_of_reads_every_task_integration_branch(branch: str, task: str | None) -> None:
    assert taskhead.task_of(branch) == task


def test_the_one_open_integration_n_pr_is_the_head() -> None:
    pulls = [_pull('pr/t/integration', 'closed', 1), _pull('pr/t/integration-2', number=2), _pull('pr/u/integration')]
    assert taskhead.integration_head('t', pulls, _BASE, lambda _h: True) == 'pr/t/integration-2'


def test_no_pr_at_all_keeps_the_default_head() -> None:
    assert taskhead.integration_head('t', [], _BASE, _never) == 'pr/t/integration'


def test_two_open_task_integration_prs_are_refused_naming_both() -> None:
    pulls = [_pull('pr/t/integration', number=1), _pull('pr/t/integration-2', number=2)]
    with pytest.raises(taskhead.HeadUnsettled) as said:
        taskhead.integration_head('t', pulls, _BASE, _never)
    assert 'pr/t/integration,' in str(said.value)
    assert 'pr/t/integration-2' in str(said.value)
    assert 'Door:' in str(said.value)


def test_closed_only_names_the_door_to_a_new_integration_n() -> None:
    with pytest.raises(taskhead.HeadUnsettled) as said:
        taskhead.integration_head('t', [_pull('pr/t/integration', 'closed')], _BASE, lambda h: h == 'pr/t/integration')
    assert 'forge pr create --head pr/t/integration-2' in str(said.value)


def test_next_head_counts_past_every_taken_suffix() -> None:
    assert taskhead.next_head('t', ['pr/t/integration', 'pr/t/integration-4', 'pr/u/integration-9']) == (
        'pr/t/integration-5'
    )


def test_every_closed_task_head_is_skipped_the_door_names_the_first_unspent_n() -> None:
    spent = {'pr/t/integration', 'pr/t/integration-2'}
    with pytest.raises(taskhead.HeadUnsettled) as said:
        taskhead.integration_head('t', [], _BASE, spent.__contains__)
    assert 'forge pr create --head pr/t/integration-3' in str(said.value)
    assert 'git branch pr/t/integration-3 pr/t/integration-2' in str(said.value)
